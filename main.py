# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 8ctet
"""Backend du plugin Decky CouchAudio.

Principe : la *réconciliation*. Toutes les 3 s (et après chaque action de
l'utilisateur), on compare l'état voulu (les réglages) à l'état réel
(pw-dump), et on corrige uniquement la différence :

    réglages ──┐
               ├──► _reconcile() ──► flux à la demande ajoutés / retirés
    pw-dump  ──┘                     casques remis en profil musique (A2DP)
                                     corrections de latence réappliquées
    _watch() ──► sortie disparue (PipeWire redémarré…) ? on la relance
             └─► casque coché déconnecté ? CouchAudio se désactive

La sortie « CouchAudio » elle-même n'est (re)créée qu'à l'activation, au
changement de mode, ou si elle a disparu : les applications qui jouent
dessus ne sont donc pas coupées quand on coche ou décoche un casque.
"""

from __future__ import annotations

import asyncio
import json
import os

import decky  # fourni par Decky Loader

from couchaudio import conf as mconf
from couchaudio import pipewire as pw
from couchaudio import synctest

WATCH_PERIOD = 3.0
MAX_RESTARTS = 5
# Deux casques au plus. Les casques Bluetooth courants ne connaissent que
# SBC et AAC, et chaque codec ne sert qu'à un casque à la fois : un troisième
# n'aurait plus de codec libre. Et la radio du Deck est déjà bien chargée.
MAX_HEADSETS = 2
SWAP_STEP_TIMEOUT = 10.0   # s accordées à chaque étape d'un échange de codecs
OFFSET_LIMITS_MS = (-200, 500)
PROFILE_FIX_DELAY = 10.0   # s entre deux tentatives de retour en A2DP
BT_CONNECT_DELAY = 30.0    # s entre deux demandes de connexion A2DP à BlueZ
STREAM_RETRY_DELAY = 6.0   # s avant de recréer un flux qui n'est pas apparu

DEFAULT_SETTINGS = {
    "enabled": False,
    "mode": mconf.MODE_FILM,
    "selected": [],             # adresses MAC des casques inclus
    "offsets_ms": {},           # correction de latence par casque (mode Film)
    "profiles": {},             # profil musique préféré par casque (codec)
    "names": {},                # noms connus, pour afficher les casques déconnectés
    "previous_default": None,   # sortie par défaut avant activation, pour la restaurer
    "restore_autoswitch": False,  # faut-il remettre la bascule auto HFP en partant ?
}


def _err(code: str, detail: str | None = None) -> dict:
    """Erreur destinée à l'interface.

    On envoie un *code* et pas une phrase : c'est l'interface qui la traduit
    dans la langue de Steam (le backend Python ne la connaît pas).
    Codes : pipewire_unreachable, profile_failed, start_failed, crash_loop,
    swap_failed.
    """
    return {"code": code, "detail": detail}


def _settings_path() -> str:
    return os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json")


def _load_settings() -> dict:
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))  # copie profonde
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            settings.update(json.load(f))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        decky.logger.warning(f"Réglages illisibles, valeurs par défaut utilisées : {e}")
    settings["selected"] = settings["selected"][:MAX_HEADSETS]
    return settings


def _save_settings(settings: dict) -> None:
    # Écriture atomique : on écrit à côté puis on renomme, pour ne jamais
    # laisser un fichier à moitié écrit si le Deck s'éteint au mauvais moment.
    path = _settings_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
    os.replace(tmp, path)


class Plugin:
    # ------------------------------------------------------------------
    # Cycle de vie (appelé par Decky)
    # ------------------------------------------------------------------

    def _init_state(self):
        """État en mémoire (séparé de _main pour pouvoir le tester sans Decky)."""
        self.settings = _load_settings()
        self.lock = asyncio.Lock()
        self.last_error = None
        self.restarts = 0
        self.missing_ticks = 0
        self.applied_offsets = {}   # node_id -> offset (ns) déjà envoyé
        self.stream_set_at = {}     # id_flux -> moment de la dernière création
        self.profile_fix_at = {}    # adresse -> dernière tentative de retour en A2DP
        self.bt_connect_at = {}     # adresse -> dernière demande de connexion A2DP
        self.notes = {}             # adresse -> code d'état à afficher (hfp_fix, codec_swap…)
        self.test_proc = None       # lecture en cours du test de synchro (pw-play)
        self.seen_headsets = set()  # casques cochés vus connectés depuis l'activation
        self.auto_off = None        # nom du casque dont la déconnexion a tout coupé
        self.swap_task = None       # échange de codecs en cours
        # Levé tant que CouchAudio est actif. Désactivé, la surveillance
        # attend ce signal et ne se réveille plus du tout (zéro activité).
        self.active = asyncio.Event()
        self.proc = pw.CombineProcess(
            os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "couchaudio.conf"),
            os.path.join(decky.DECKY_PLUGIN_LOG_DIR, "pipewire.log"),
        )

    async def _main(self):
        self._init_state()
        if self.proc.kill_stale():
            decky.logger.info("Ancien processus de sortie combinée arrêté")

        if self.settings["enabled"]:
            async with self.lock:
                await self._activate()
        self.watch_task = asyncio.get_event_loop().create_task(self._watch())
        decky.logger.info("CouchAudio démarré")

    async def _unload(self):
        # Le plugin s'arrête (rechargement, mise à jour de Decky…) : on remet
        # le système dans son état normal, mais on garde « enabled » pour
        # tout réactiver au prochain chargement.
        for name in ("watch_task", "swap_task"):
            task = getattr(self, name, None)
            if task:
                task.cancel()
        await self.stop_sync_test()
        async with self.lock:
            await self._deactivate()
        decky.logger.info("CouchAudio arrêté")

    async def _uninstall(self):
        pass  # _unload a déjà tout nettoyé, et on n'a rien installé ailleurs

    # ------------------------------------------------------------------
    # Méthodes appelées par l'interface
    # ------------------------------------------------------------------

    async def get_state(self) -> dict:
        s = self.settings
        try:
            snap = await pw.snapshot()
        except Exception as e:  # PipeWire inaccessible, etc.
            return {**self._public_settings(), "headsets": [], "running": False,
                    "error": _err("pipewire_unreachable", str(e))}

        headsets = []
        seen = set()
        for h in snap.headsets:
            seen.add(h.address)
            sid = mconf.stream_id(h.address)
            headsets.append({
                **h.to_dict(),
                "present": True,
                "streaming": sid in snap.live_streams,
                "note": self.notes.get(h.address),
            })
        # Casques cochés mais absents : on les montre quand même, pour pouvoir
        # les décocher et comprendre pourquoi ils ne reçoivent rien.
        for address in s["selected"]:
            if address not in seen:
                headsets.append({
                    "address": address, "name": s["names"].get(address, address),
                    "present": False, "streaming": False, "music": False,
                    "profiles": [], "active_profile": None, "node_id": None,
                    "codec": None, "latency_ms": None, "note": None,
                })

        return {
            **self._public_settings(),
            "headsets": headsets,
            "running": snap.combine_node_id is not None,
            "sync_test": self._sync_test_running(),
            "error": self.last_error,
            "max_headsets": MAX_HEADSETS,
            "auto_off": self.auto_off,
        }

    async def set_enabled(self, enabled: bool) -> dict:
        async with self.lock:
            self.restarts = 0
            self.auto_off = None
            self.settings["enabled"] = bool(enabled)
            _save_settings(self.settings)
            if enabled:
                await self._activate()
            else:
                await self._deactivate()
        return await self.get_state()

    async def set_mode(self, mode: str) -> dict:
        if mode not in (mconf.MODE_FILM, mconf.MODE_GAME):
            raise ValueError(f"mode inconnu : {mode}")
        async with self.lock:
            self.restarts = 0
            self.settings["mode"] = mode
            _save_settings(self.settings)
            if self.settings["enabled"]:
                # Seul cas où l'on recrée la sortie : la compensation de
                # latence ne peut pas changer à chaud.
                await self._start_combine()
        return await self.get_state()

    async def set_selected(self, address: str, selected: bool) -> dict:
        async with self.lock:
            current = [a for a in self.settings["selected"] if a != address]
            if selected and len(current) >= MAX_HEADSETS:
                decky.logger.info(f"{address} refusé : {MAX_HEADSETS} casques maximum")
                return await self.get_state()
            if selected:
                current.append(address)
            self.settings["selected"] = current
            _save_settings(self.settings)
            if self.settings["enabled"]:
                # Pas de relance : on ajoute/retire juste le flux du casque.
                await self._reconcile(await pw.snapshot())
        return await self.get_state()

    async def set_offset(self, address: str, offset_ms: int) -> dict:
        lo, hi = OFFSET_LIMITS_MS
        async with self.lock:
            self.settings["offsets_ms"][address] = max(lo, min(hi, int(offset_ms)))
            _save_settings(self.settings)
            # combine-stream recalcule ses retards dès qu'une latence change.
            await self._sync_offsets(await pw.snapshot())
        return await self.get_state()

    async def set_profile(self, address: str, profile_index: int) -> dict:
        async with self.lock:
            if self.last_error and self.last_error["code"] in ("profile_failed", "swap_failed"):
                self.last_error = None  # nouvel essai : on efface l'ancien échec
            snap = await pw.snapshot()
            for h in snap.headsets:
                if h.address != address:
                    continue
                chosen = next((p for p in h.profiles if p.index == profile_index), None)
                if chosen is None:
                    break
                if chosen.in_use_by:
                    # Codec occupé par l'autre casque : on échange leurs codecs.
                    # Ça prend plusieurs secondes : on le fait en tâche de fond,
                    # l'interface suit l'avancement grâce aux notes des casques.
                    plan = pw.plan_codec_swap(snap, address, profile_index)
                    if plan is None:
                        decky.logger.info(f"{h.name} : {chosen.codec} pris par {chosen.in_use_by}, échange impossible")
                    elif self.swap_task is None or self.swap_task.done():
                        self.notes[plan.me.address] = self.notes[plan.other.address] = "codec_swap"
                        self.swap_task = asyncio.get_event_loop().create_task(self._swap_codecs(plan))
                    return await self.get_state()
                self.settings["profiles"][address] = chosen.name
                _save_settings(self.settings)
                if not await pw.set_profile(h.device_id, profile_index):
                    self.last_error = _err("profile_failed", h.name)
                break
        await asyncio.sleep(1.0)  # le casque renégocie son codec
        return await self.get_state()

    async def start_sync_test(self) -> dict:
        """Joue 15 s de clics dans la sortie CouchAudio (voir synctest.py)."""
        await self.stop_sync_test()
        path = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "synctest.wav")
        if not os.path.exists(path):
            synctest.write_wav(path)
        self.test_proc = await asyncio.create_subprocess_exec(
            "pw-play", "--target", mconf.COMBINE_NODE_NAME,
            "-P", "media.name=CouchAudio sync test", path,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            env=pw.subprocess_env(),
        )
        return await self.get_state()

    async def stop_sync_test(self) -> dict | None:
        proc, self.test_proc = getattr(self, "test_proc", None), None
        if proc is not None and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 2.0)
            except asyncio.TimeoutError:
                proc.kill()
        return await self.get_state() if hasattr(self, "settings") else None

    def _sync_test_running(self) -> bool:
        return self.test_proc is not None and self.test_proc.returncode is None

    # ------------------------------------------------------------------
    # Activation / désactivation (appeler sous self.lock)
    # ------------------------------------------------------------------

    def _public_settings(self) -> dict:
        s = self.settings
        return {k: s[k] for k in ("enabled", "mode", "selected", "offsets_ms")}

    async def _activate(self) -> None:
        self.active.set()
        self.seen_headsets = set()
        await self._disable_autoswitch()
        # On mémorise la sortie d'avant UNIQUEMENT ici, à l'activation. Lors
        # d'une relance (plantage, PipeWire redémarré…), la sortie par défaut
        # peut être momentanément vide : la mémoriser à ce moment-là ferait
        # oublier la vraie sortie d'origine.
        try:
            snap = await pw.snapshot()
            if snap.default_sink != mconf.COMBINE_NODE_NAME:
                self.settings["previous_default"] = snap.default_sink
                _save_settings(self.settings)
        except Exception as e:
            decky.logger.warning(f"Lecture de la sortie par défaut : {e}")
        await self._start_combine(take_default=True)

    async def _deactivate(self) -> None:
        self.active.clear()
        if self._sync_test_running():
            self.test_proc.terminate()
        await self._stop_combine()
        await self._restore_autoswitch()
        self.notes.clear()

    async def _disable_autoswitch(self) -> None:
        """Empêche WirePlumber de passer un casque en mode appel (HFP).

        Il le fait dès qu'une application ouvre le micro d'un casque. En HFP,
        un seul casque peut recevoir du son à la fois : c'est exactement ce
        qu'on veut éviter. Le réglage n'est changé que pour la session en
        cours, et on le remet comme avant en désactivant le plugin.
        """
        if await pw.get_autoswitch() is True and await pw.set_autoswitch(False):
            if not self.settings["restore_autoswitch"]:
                self.settings["restore_autoswitch"] = True
                _save_settings(self.settings)
            decky.logger.info("Bascule automatique vers le mode appel désactivée")

    async def _restore_autoswitch(self) -> None:
        if self.settings["restore_autoswitch"]:
            await pw.set_autoswitch(True)
            self.settings["restore_autoswitch"] = False
            _save_settings(self.settings)

    async def _start_combine(self, take_default: bool = False) -> None:
        """(Re)crée la sortie combinée avec le mode actuel.

        take_default : en faire la sortie par défaut dans tous les cas
        (activation). Sinon (relance), seulement si personne d'autre n'a pris
        la place : si l'utilisateur a choisi une autre sortie, on la respecte.
        """
        self.last_error = None
        try:
            old = await pw.snapshot()
            if old.combine_node_id is not None:
                await pw.delete_metadata(old.combine_node_id)  # retire proprement les flux
        except Exception:
            pass

        await self.proc.start(mconf.build_conf(self.settings["mode"]))
        self.applied_offsets.clear()
        self.stream_set_at.clear()
        self.missing_ticks = 0

        # On attend que la sortie apparaisse, puis on en fait la sortie par défaut.
        for _ in range(20):
            await asyncio.sleep(0.25)
            snap = await pw.snapshot()
            if snap.combine_node_id is not None:
                break
        else:
            self.last_error = _err("start_failed")
            return

        if take_default or snap.default_sink in (None, mconf.COMBINE_NODE_NAME):
            await pw.set_default_sink(mconf.COMBINE_NODE_NAME)
        await self._reconcile(snap)

    async def _stop_combine(self) -> None:
        """Arrête la sortie combinée et rend la main au système."""
        try:
            snap = await pw.snapshot()
            if snap.combine_node_id is not None:
                await pw.delete_metadata(snap.combine_node_id)
        except Exception:
            pass
        await self.proc.stop()
        try:
            snap = await pw.snapshot()
            # On ne rend la sortie par défaut que si c'est encore la nôtre :
            # si l'utilisateur en a choisi une autre entre-temps, on la respecte.
            if snap.default_sink == mconf.COMBINE_NODE_NAME:
                previous = self.settings.get("previous_default")
                if previous and previous != mconf.COMBINE_NODE_NAME:
                    await pw.set_default_sink(previous)
                else:
                    await pw.clear_default_sink()
            await self._clean_orphan_keys(snap)
            # Les corrections de latence n'ont plus lieu d'être.
            for h in snap.headsets:
                if h.node_id is not None and self.applied_offsets.get(h.node_id, 0) != 0:
                    await pw.set_latency_offset(h.node_id, 0)
        except Exception as e:
            decky.logger.warning(f"Rétablissement de l'état audio : {e}")
        self.applied_offsets.clear()

    # ------------------------------------------------------------------
    # Réconciliation (appeler sous self.lock)
    # ------------------------------------------------------------------

    async def _reconcile(self, snap) -> None:
        if not self.settings["enabled"]:
            return
        self._remember_names(snap)
        await self._clean_orphan_keys(snap)
        await self._disable_autoswitch()   # WirePlumber a pu redémarrer
        await self._fix_profiles(snap)
        await self._sync_streams(snap)
        await self._sync_offsets(snap)

    def _remember_names(self, snap) -> None:
        names = self.settings["names"]
        changed = False
        for h in snap.headsets:
            if names.get(h.address) != h.name:
                names[h.address] = h.name
                changed = True
        if changed:
            _save_settings(self.settings)

    async def _clean_orphan_keys(self, snap) -> None:
        """Efface les flux déclarés pour une ancienne sortie (plantage, redémarrage…)."""
        for subject in list(snap.on_demand):
            if subject != snap.combine_node_id and subject not in snap.object_ids:
                await pw.delete_metadata(subject)

    async def _fix_profiles(self, snap) -> None:
        """Remet en profil musique (A2DP) les casques cochés qui n'y sont pas.

        Aussi : un casque en SBC-XQ (choisi avant la v0.4, ou par WirePlumber)
        repasse sur un codec stable (voir pw.EXCLUDED_CODECS).
        """
        now = asyncio.get_event_loop().time()
        selected = self.settings["selected"]
        for h in snap.headsets:
            bad_codec = h.music and h.codec in pw.EXCLUDED_CODECS
            if h.address not in selected or (h.music and not bad_codec):
                if self.notes.get(h.address) != "codec_swap":
                    self.notes.pop(h.address, None)
                continue
            if h.profiles:
                # Le profil musique existe : on y retourne (codec préféré si connu).
                if now - self.profile_fix_at.get(h.address, -1e9) < PROFILE_FIX_DELAY:
                    continue
                self.profile_fix_at[h.address] = now
                # On évite les codecs déjà pris par un autre casque (PipeWire
                # refuserait), en gardant le codec préféré s'il est libre.
                free = [p for p in h.profiles if not p.in_use_by] or h.profiles
                pref = self.settings["profiles"].get(h.address)
                target = next((p for p in free if p.name == pref), None) \
                    or max(free, key=lambda p: p.priority)
                self.notes[h.address] = "codec_fix" if bad_codec else "hfp_fix"
                decky.logger.info(f"{h.name} : {h.active_profile_name} → {target.name}")
                await pw.set_profile(h.device_id, target.index)
            else:
                # Aucun profil musique : le canal A2DP est fermé côté Bluetooth.
                # On demande à BlueZ de le rouvrir.
                if now - self.bt_connect_at.get(h.address, -1e9) < BT_CONNECT_DELAY:
                    continue
                self.bt_connect_at[h.address] = now
                self.notes[h.address] = "a2dp_reconnect"
                ok = await pw.bt_connect_a2dp(h.address)
                decky.logger.info(f"{h.name} : connexion A2DP demandée ({'ok' if ok else 'échec'})")

    async def _sync_streams(self, snap) -> None:
        """Ajoute/retire les flux à la demande pour coller aux casques cochés.

        Un casque reçoit un flux seulement s'il est coché ET présent ET en
        profil musique. Le flux vise le nom exact de sa sortie.
        """
        cid = snap.combine_node_id
        if cid is None:
            return
        now = asyncio.get_event_loop().time()
        selected = self.settings["selected"]
        wanted = {
            mconf.stream_id(h.address): mconf.stream_value(h.node_name)
            for h in snap.headsets
            if h.address in selected and h.node_id is not None and h.music
        }
        current = snap.on_demand.get(cid, {})

        for sid, value in wanted.items():
            alive = sid in snap.live_streams
            if current.get(sid) == value and alive:
                continue
            if current.get(sid) == value and now - self.stream_set_at.get(sid, -1e9) < STREAM_RETRY_DELAY:
                continue  # créé il y a peu : on lui laisse le temps d'apparaître
            if sid in current:
                await pw.delete_metadata(cid, mconf.ON_DEMAND_PREFIX + sid)
            await pw.set_metadata(cid, mconf.ON_DEMAND_PREFIX + sid, value)
            self.stream_set_at[sid] = now
            decky.logger.info(f"Flux ajouté vers {value['target.object']}")

        for sid in current:
            if sid not in wanted:
                await pw.delete_metadata(cid, mconf.ON_DEMAND_PREFIX + sid)
                self.stream_set_at.pop(sid, None)
                decky.logger.info(f"Flux retiré : {sid}")

    def _desired_offset_ns(self, address: str) -> int:
        s = self.settings
        if s["enabled"] and s["mode"] == mconf.MODE_FILM and address in s["selected"]:
            return int(s["offsets_ms"].get(address, 0)) * 1_000_000
        return 0

    async def _sync_offsets(self, snap) -> None:
        """Envoie à chaque casque connecté sa correction de latence, si elle a changé.

        On se souvient de ce qu'on a déjà envoyé (par node_id) : quand un casque
        se reconnecte, il reçoit un nouveau node_id, donc on renvoie la valeur.
        """
        for h in snap.headsets:
            if h.node_id is None:
                continue
            want = self._desired_offset_ns(h.address)
            if self.applied_offsets.get(h.node_id) == want:
                continue
            if await pw.set_latency_offset(h.node_id, want):
                decky.logger.info(f"Latence {h.name} : {want // 1_000_000:+d} ms")
            self.applied_offsets[h.node_id] = want  # même en cas d'échec : pas de boucle

    # ------------------------------------------------------------------
    # Échange de codecs entre deux casques
    # ------------------------------------------------------------------

    async def _wait_until(self, check, timeout: float | None = None):
        """Relit PipeWire toutes les 0,5 s jusqu'à ce que check(snap) soit vrai."""
        # (Pas de « timeout=SWAP_STEP_TIMEOUT » en argument : Python figerait
        # la valeur à la définition de la fonction.)
        timeout = SWAP_STEP_TIMEOUT if timeout is None else timeout
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(0.5)
            try:
                snap = await pw.snapshot()
            except Exception:
                continue
            if check(snap):
                return snap
        return None

    async def _swap_codecs(self, plan) -> None:
        """Donne à `me` le codec de `other`, et à `other` celui de `me`.

        Chaque point d'entrée A2DP ne sert qu'à un casque : impossible de
        passer directement l'un ou l'autre sur le codec occupé (blocage).
        On libère donc d'abord un point d'entrée en fermant brièvement le
        canal musique de `me`.  Exemple, Bose en AAC qui veut SBC :

                     point « sbc »        point « aac »
          départ     Buds                 Bose
          1.         Buds                 (libre)    Bose : canal musique fermé
          2.         (libre)              Buds       Buds : passe en AAC
          3.         Bose                 Buds       Bose : rouvert, prend le seul libre
          4.         profil SBC du Bose enregistré (WirePlumber s'en souviendra)
        """
        me, other, want = plan.me, plan.other, plan.want

        def find(snap, address):
            return next((h for h in snap.headsets if h.address == address), None)

        async with self.lock:
            decky.logger.info(f"Échange : {me.name} → {want.codec}, {other.name} → {plan.other_target.codec}")
            ok = False
            try:
                # 1. Fermer le canal musique de `me` libère son point d'entrée.
                await pw.bt_disconnect_a2dp(me.address)
                freed = await self._wait_until(
                    lambda s: (h := find(s, me.address)) is None or not h.music)
                if freed is None:
                    raise RuntimeError("canal musique toujours ouvert")
                # 2. `other` prend l'ancien point d'entrée de `me`.
                await pw.set_profile(other.device_id, plan.other_target.index)
                other_ep = pw.codec_endpoint(plan.other_target.codec)
                if await self._wait_until(
                        lambda s: (h := find(s, other.address)) is not None and h.endpoint == other_ep) is None:
                    raise RuntimeError(f"{other.name} n'a pas changé de codec")
                self.settings["profiles"][other.address] = plan.other_target.name
                ok = True
            except Exception as e:
                decky.logger.error(f"Échange de codecs : {e}")
            finally:
                # 3. Quoi qu'il arrive, on rouvre le canal musique de `me`.
                await pw.bt_connect_a2dp(me.address)
                snap = await self._wait_until(
                    lambda s: (h := find(s, me.address)) is not None
                    and any(p.name == want.name for p in h.profiles))
            # 4. On fixe son profil : WirePlumber pourrait sinon remettre l'ancien.
            h = find(snap, me.address) if snap else None
            p = next((p for p in h.profiles if p.name == want.name), None) if h else None
            want_ep = pw.codec_endpoint(want.codec)
            if ok and p is not None and await pw.set_profile(h.device_id, p.index):
                ok = await self._wait_until(
                    lambda s: (x := find(s, me.address)) is not None and x.endpoint == want_ep) is not None
            else:
                ok = False
            if ok:
                self.settings["profiles"][me.address] = want.name
                decky.logger.info(f"Échange réussi : {me.name} en {want.codec}")
            else:
                self.last_error = _err("swap_failed", me.name)
            _save_settings(self.settings)
            for address in (me.address, other.address):
                self.notes.pop(address, None)
            await asyncio.sleep(1.0)  # le casque renégocie son codec
            if self.settings["enabled"]:
                await self._reconcile(await pw.snapshot())

    # ------------------------------------------------------------------
    # Déconnexion d'un casque
    # ------------------------------------------------------------------

    async def _check_lost_headsets(self, snap) -> bool:
        """Désactive CouchAudio si un casque coché s'est déconnecté.

        Un casque qui disparaît de PipeWire n'est pas forcément déconnecté :
        PipeWire redémarre par exemple au passage mode Jeu ↔ Bureau. On
        demande donc confirmation à BlueZ avant de tout couper.
        Renvoie True si CouchAudio vient d'être désactivé.
        """
        selected = set(self.settings["selected"])
        present = {h.address for h in snap.headsets} & selected
        missing = (self.seen_headsets & selected) - present
        lost = [a for a in sorted(missing) if await pw.bt_connected(a) is False]
        # Encore connecté côté Bluetooth (ou BlueZ muet) : on revérifiera au prochain tour.
        self.seen_headsets = present | (missing - set(lost))
        if not lost:
            return False
        names = ", ".join(self.settings["names"].get(a, a) for a in lost)
        decky.logger.info(f"Casque déconnecté ({names}) : CouchAudio se désactive")
        self.settings["enabled"] = False
        _save_settings(self.settings)
        await self._deactivate()
        self.auto_off = names
        try:
            await decky.emit("auto_off", names)  # notification, même menu fermé
        except Exception as e:
            decky.logger.warning(f"Notification : {e}")
        return True

    # ------------------------------------------------------------------
    # Surveillance
    # ------------------------------------------------------------------

    async def _watch(self) -> None:
        while True:
            # Désactivé : on attend ici, sans aucun réveil, qu'on nous réactive.
            await self.active.wait()
            await asyncio.sleep(WATCH_PERIOD)
            try:
                async with self.lock:
                    if not self.settings["enabled"]:
                        continue
                    snap = await pw.snapshot()
                    if await self._check_lost_headsets(snap):
                        continue
                    # Processus mort, OU processus vivant mais sortie disparue
                    # (PipeWire a redémarré : le module s'est détruit tout seul).
                    if not self.proc.running or snap.combine_node_id is None:
                        self.missing_ticks += 1
                        if self.proc.running and self.missing_ticks < 2:
                            continue  # on laisse une chance (démarrage en cours)
                        if self.restarts >= MAX_RESTARTS:
                            self.last_error = _err("crash_loop")
                            continue
                        self.restarts += 1
                        decky.logger.warning(f"Sortie combinée absente, relance {self.restarts}/{MAX_RESTARTS}")
                        await self._start_combine()
                        continue
                    self.missing_ticks = 0
                    self.restarts = 0
                    await self._reconcile(snap)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                decky.logger.error(f"Surveillance : {e}")
