# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 8ctet
"""Accès à PipeWire, WirePlumber et BlueZ via leurs outils en ligne de commande.

Pourquoi les outils CLI (pw-dump, pw-cli, pw-metadata, wpctl, bluetoothctl)
plutôt qu'une bibliothèque Python ? Ils sont installés partout où PipeWire
l'est (donc sur SteamOS, dont le système est en lecture seule), et le Python
embarqué de Decky ne contient pas de binding PipeWire.

Vocabulaire PipeWire utilisé ici :

    Device (le casque, bluez_card.AA_BB…)  ── porte les *profils* :
      │                                        a2dp-sink*  = musique (stéréo)
      │                                        headset-head-unit* = appel (HFP)
      └── Node « Audio/Sink » (bluez_output.AA_BB….1)  ── reçoit l'audio
    Metadata « default »  ── sortie par défaut + flux à la demande de CouchAudio
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field, asdict

from .conf import COMBINE_NODE_NAME, ON_DEMAND_PREFIX

# Profils « musique » : ceux qui permettent plusieurs casques en parallèle.
#   a2dp-sink*      : Bluetooth classique, stéréo (SBC, AAC, LDAC…)
#   bap-sink/duplex : Bluetooth LE Audio (codec LC3)
# Les profils « appel » (headset-head-unit*, HFP) sont exclus : son mono, et
# la puce ne tient en pratique qu'un seul lien voix à la fois.
MUSIC_PROFILE_PREFIXES = ("a2dp-sink", "bap-sink", "bap-duplex")

A2DP_SINK_UUID = "0000110b-0000-1000-8000-00805f9b34fb"
AUTOSWITCH_SETTING = "bluetooth.autoswitch-to-headset-profile"


def subprocess_env() -> dict[str, str]:
    """Environnement propre pour lancer les outils système.

    1. Le Python de Decky est empaqueté avec PyInstaller, qui modifie
       LD_LIBRARY_PATH pour charger ses propres bibliothèques. Un programme
       système lancé avec cet environnement chargerait de mauvaises versions
       de bibliothèques et planterait. PyInstaller garde l'original dans
       LD_LIBRARY_PATH_ORIG : on le remet en place.
    2. Les outils PipeWire trouvent le serveur de la session grâce à
       XDG_RUNTIME_DIR (/run/user/<uid>), que le service Decky ne définit
       pas forcément.
    """
    env = dict(os.environ)
    orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig:
        env["LD_LIBRARY_PATH"] = orig
    else:
        env.pop("LD_LIBRARY_PATH", None)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return env


async def run(*args: str, timeout: float = 5.0) -> tuple[int, str, str]:
    """Lance une commande et renvoie (code retour, stdout, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=subprocess_env(),
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "", f"délai dépassé : {' '.join(args)}"
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


# --------------------------------------------------------------------------
# Lecture de l'état (pw-dump)
# --------------------------------------------------------------------------

@dataclass
class Profile:
    index: int
    name: str
    description: str
    priority: int = 0
    codec: str | None = None      # « sbc », « aac »… (None : profil auto)
    in_use_by: str | None = None  # nom de l'autre casque qui occupe déjà ce codec
    swappable: bool = False       # occupé, mais un échange de codecs est possible


# Codecs qui partagent le point d'entrée A2DP d'un autre (code de PipeWire,
# champ endpoint_name des fichiers a2dp-codec-*.c). Exemple : SBC-XQ passe
# par le point d'entrée « sbc » ; si un casque est en SBC, un autre ne peut
# donc pas passer en SBC-XQ.
SHARED_ENDPOINT = {
    "sbc_xq": "sbc",
    "aac_eld": "aac",
    "opus_05_51": "opus_05",
    "opus_05_71": "opus_05",
    "opus_05_pro": "opus_05_duplex",
}


# Codecs jamais proposés ni utilisés par CouchAudio.
#   SBC-XQ : SBC poussé à un débit plus élevé (~550 kbit/s au lieu de ~330).
#   Avec deux casques sur la même radio, le son décroche (constaté sur le
#   Deck). Et comme il prend le point d'entrée de SBC, il n'apporte aucun
#   codec de plus : autant rester en SBC.
EXCLUDED_CODECS = {"sbc_xq"}


def codec_endpoint(codec: str | None) -> str | None:
    """Point d'entrée A2DP utilisé par un codec."""
    return SHARED_ENDPOINT.get(codec, codec) if codec else None


def profile_codec(description: str) -> str | None:
    """Codec d'un profil, lu dans sa description.

    « High Fidelity Playback (A2DP Sink, codec SBC-XQ) » → « sbc_xq », écrit
    comme la propriété api.bluez5.codec des sorties, pour pouvoir comparer.
    """
    m = re.search(r"codec ([\w-]+)", description or "")
    return m.group(1).lower().replace("-", "_") if m else None


@dataclass
class Headset:
    address: str                 # adresse MAC, identifiant stable du casque
    name: str                    # nom lisible
    device_id: int
    profiles: list[Profile] = field(default_factory=list)  # profils musique dispo
    active_profile: int | None = None
    active_profile_name: str | None = None
    node_id: int | None = None   # None = pas de sortie audio active
    node_name: str | None = None
    codec: str | None = None
    latency_offset_ns: int | None = None
    # Latence que le casque annonce (ms), sans notre correction : c'est elle
    # que la compensation du mode Film utilise. Souvent approximative.
    latency_ms: int | None = None

    @property
    def music(self) -> bool:
        """Le casque est-il dans un profil musique (A2DP / LE Audio) ?"""
        return bool(self.active_profile_name) and self.active_profile_name.startswith(MUSIC_PROFILE_PREFIXES)

    @property
    def endpoint(self) -> str | None:
        """Point d'entrée A2DP que ce casque occupe (None s'il n'est pas en musique)."""
        return codec_endpoint(self.codec) if self.music else None

    def to_dict(self) -> dict:
        return {**asdict(self), "music": self.music}


@dataclass
class Snapshot:
    headsets: list[Headset]
    default_sink: str | None     # sortie par défaut choisie (configured)
    combine_node_id: int | None  # notre sortie virtuelle, si elle existe
    # Flux à la demande déclarés dans la metadata : {sujet: {id_flux: valeur}}
    on_demand: dict[int, dict[str, dict]] = field(default_factory=dict)
    # Flux à la demande qui existent réellement (id_flux), côté nœuds
    live_streams: set[str] = field(default_factory=set)
    object_ids: set[int] = field(default_factory=set)


def _first(params: dict, key: str) -> dict:
    values = params.get(key) or []
    return values[0] if values and isinstance(values[0], dict) else {}


def _latency_offset(params: dict) -> int | None:
    # Le paramètre Props d'un nœud peut contenir plusieurs objets
    # (convertisseur audio + pilote bluez) : on cherche dans tous.
    for props in params.get("Props") or []:
        if isinstance(props, dict) and "latencyOffsetNsec" in props:
            return int(props["latencyOffsetNsec"])
    return None


def _json_value(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def parse_dump(objects: list[dict]) -> Snapshot:
    """Transforme la sortie JSON de `pw-dump` en données utiles au plugin."""
    devices: dict[int, Headset] = {}
    sinks: list[tuple[dict, dict, int]] = []
    port_latency: dict[int, dict] = {}  # node_id -> paramètre Latency d'un port d'entrée
    snap = Snapshot(headsets=[], default_sink=None, combine_node_id=None)

    for obj in objects:
        otype = obj.get("type", "")
        info = obj.get("info") or {}
        props = info.get("props") or {}
        params = info.get("params") or {}
        snap.object_ids.add(obj.get("id"))

        if otype.endswith(":Device") and props.get("device.api") == "bluez5":
            address = props.get("api.bluez5.address")
            if not address:
                continue
            active = _first(params, "Profile")
            devices[obj["id"]] = Headset(
                address=address,
                name=props.get("device.description") or props.get("device.alias") or address,
                device_id=obj["id"],
                profiles=[
                    Profile(p["index"], p["name"], p.get("description", p["name"]),
                            int(p.get("priority", 0)), profile_codec(p.get("description", "")))
                    for p in params.get("EnumProfile") or []
                    if isinstance(p, dict)
                    and str(p.get("name", "")).startswith(MUSIC_PROFILE_PREFIXES)
                    and p.get("available") != "no"
                    and profile_codec(p.get("description", "")) not in EXCLUDED_CODECS
                ],
                active_profile=active.get("index"),
                active_profile_name=active.get("name"),
            )

        elif otype.endswith(":Node"):
            name = str(props.get("node.name", ""))
            if props.get("media.class") == "Audio/Sink":
                if name == COMBINE_NODE_NAME:
                    snap.combine_node_id = obj["id"]
                elif name.startswith("bluez_output."):
                    sinks.append((props, params, obj["id"]))
            if props.get("combine.on-demand-id") and name.startswith(f"output.{COMBINE_NODE_NAME}_"):
                snap.live_streams.add(props["combine.on-demand-id"])

        elif otype.endswith(":Port") and info.get("direction") == "input":
            # La latence d'une sortie se lit sur ses ports d'entrée, dans
            # l'entrée Latency de direction « Input » (vérifié sur le Deck).
            node_id = props.get("node.id")
            for lat in params.get("Latency") or []:
                if isinstance(lat, dict) and lat.get("direction") == "Input":
                    port_latency.setdefault(node_id, lat)

        elif otype.endswith(":Metadata") and (obj.get("props") or {}).get("metadata.name") == "default":
            for entry in obj.get("metadata") or []:
                key = entry.get("key") or ""
                subject = entry.get("subject")
                if subject == 0 and key == "default.configured.audio.sink":
                    value = _json_value(entry.get("value"))
                    if isinstance(value, dict):
                        snap.default_sink = value.get("name")
                elif key.startswith(ON_DEMAND_PREFIX):
                    value = _json_value(entry.get("value"))
                    snap.on_demand.setdefault(subject, {})[key[len(ON_DEMAND_PREFIX):]] = value

    # On rattache chaque sortie à son casque grâce à device.id.
    for props, params, node_id in sinks:
        dev = devices.get(props.get("device.id"))
        if dev is None or dev.node_id is not None:
            continue
        dev.node_id = node_id
        dev.node_name = props.get("node.name")
        dev.codec = props.get("api.bluez5.codec")
        dev.latency_offset_ns = _latency_offset(params)
        lat = port_latency.get(node_id)
        if lat:
            # Seuls les termes en ns et en échantillons (48 kHz) sont utilisés
            # par les sorties Bluetooth ; on retire notre propre correction.
            ns = int(lat.get("minNs", 0)) + int(lat.get("minRate", 0)) * 1_000_000_000 // 48000
            dev.latency_ms = round((ns - (dev.latency_offset_ns or 0)) / 1_000_000)

    # Un point d'entrée A2DP ne sert qu'à un casque à la fois : si les Buds
    # sont en SBC, le Bose ne peut pas passer en SBC. PipeWire refuse avec
    # « endpoint … in use ». On note qui l'occupe, et si un échange est possible.
    for dev in devices.values():
        for p in dev.profiles:
            holder = _endpoint_holder(devices.values(), dev, p)
            if holder is not None:
                p.in_use_by = holder.name
                p.swappable = _swap_target(dev, p, holder) is not None

    snap.headsets = sorted(devices.values(), key=lambda h: h.name.lower())
    return snap


def _endpoint_holder(headsets, me: Headset, p: Profile) -> Headset | None:
    """Autre casque qui occupe le point d'entrée du profil p (ou None)."""
    want = codec_endpoint(p.codec)
    return next((o for o in headsets if o is not me and want and o.endpoint == want), None)


def _swap_target(me: Headset, want: Profile, holder: Headset) -> Profile | None:
    """Profil où envoyer `holder` pour que `me` puisse prendre `want`.

    Échange : `holder` prend le point d'entrée que `me` occupe aujourd'hui.
    Impossible si `me` n'est pas en musique, ou si `holder` ne sait pas
    utiliser ce codec (casque SBC seul, par exemple).
    """
    mine = me.endpoint
    if mine is None or mine == codec_endpoint(want.codec):
        return None
    return next((q for q in holder.profiles if codec_endpoint(q.codec) == mine), None)


@dataclass
class SwapPlan:
    """Échange de codecs entre deux casques (voir main.py, _swap_codecs)."""
    me: Headset           # le casque dont l'utilisateur change le codec
    want: Profile         # le profil qu'il veut, occupé par `other`
    other: Headset        # le casque qui occupe ce codec
    other_target: Profile  # le profil où l'on envoie `other` (l'ancien codec de `me`)


def plan_codec_swap(snap: Snapshot, address: str, profile_index: int) -> SwapPlan | None:
    """Prépare l'échange si le profil demandé est pris par l'autre casque."""
    me = next((h for h in snap.headsets if h.address == address), None)
    want = next((p for p in me.profiles if p.index == profile_index), None) if me else None
    if want is None:
        return None
    other = _endpoint_holder(snap.headsets, me, want)
    target = _swap_target(me, want, other) if other else None
    return SwapPlan(me, want, other, target) if target else None



async def snapshot() -> Snapshot:
    code, out, err = await run("pw-dump", timeout=8.0)
    if code != 0:
        raise RuntimeError(f"pw-dump a échoué : {err.strip()}")
    return parse_dump(json.loads(out))


# --------------------------------------------------------------------------
# Actions PipeWire
# --------------------------------------------------------------------------

async def set_latency_offset(node_id: int, offset_ns: int) -> bool:
    """Déclare au nœud qu'il a `offset_ns` de latence en plus (ou en moins).

    C'est la même chose que la « compensation de latence » de pavucontrol.
    La latence déclarée sert à deux choses :
      - le module combine-stream aligne les casques à partir d'elle ;
      - les lecteurs vidéo retardent l'image d'autant.
    """
    code, _, err = await run(
        "pw-cli", "set-param", str(node_id), "Props",
        json.dumps({"latencyOffsetNsec": int(offset_ns)}),
    )
    return code == 0 and "error" not in err.lower()


async def set_profile(device_id: int, profile_index: int) -> bool:
    """Change le profil (et donc le codec) d'un casque. `save` : WirePlumber s'en souviendra."""
    code, _, _ = await run(
        "pw-cli", "set-param", str(device_id), "Profile",
        json.dumps({"index": int(profile_index), "save": True}),
    )
    return code == 0


async def set_metadata(subject: int, key: str, value) -> bool:
    """Écrit une clé JSON dans la metadata `default`."""
    code, _, _ = await run(
        "pw-metadata", "-n", "default", str(subject), key,
        json.dumps(value), "Spa:String:JSON",
    )
    return code == 0


async def delete_metadata(subject: int, key: str | None = None) -> bool:
    """Efface une clé (ou toutes les clés du sujet si key est None)."""
    args = ["pw-metadata", "-n", "default", "-d", str(subject)]
    if key:
        args.append(key)
    code, _, _ = await run(*args)
    return code == 0


async def set_default_sink(node_name: str) -> bool:
    """Choisit la sortie par défaut du système (ce que fait `wpctl set-default`)."""
    return await set_metadata(0, "default.configured.audio.sink", {"name": node_name})


async def clear_default_sink() -> bool:
    """Oublie la sortie par défaut choisie : WirePlumber reprend son choix automatique."""
    return await delete_metadata(0, "default.configured.audio.sink")


# --------------------------------------------------------------------------
# WirePlumber et BlueZ
# --------------------------------------------------------------------------

async def get_autoswitch() -> bool | None:
    """Lit le réglage WirePlumber qui bascule un casque en mode appel (HFP)
    dès qu'une application ouvre son micro. None si illisible."""
    code, out, _ = await run("wpctl", "settings", AUTOSWITCH_SETTING)
    if code != 0:
        return None
    # Sortie attendue : « Value: true »
    value = out.strip().rsplit(":", 1)[-1].strip().lower()
    return {"true": True, "false": False}.get(value)


async def set_autoswitch(enabled: bool) -> bool:
    """Change ce réglage pour la session en cours seulement (sans --save)."""
    code, _, _ = await run("wpctl", "settings", AUTOSWITCH_SETTING, "true" if enabled else "false")
    return code == 0


async def bt_connect_a2dp(address: str) -> bool:
    """Demande à BlueZ d'ouvrir le canal musique (A2DP) d'un casque déjà connecté."""
    code, out, _ = await run("bluetoothctl", "connect", address, A2DP_SINK_UUID, timeout=15.0)
    return code == 0 and "successful" in out.lower()


async def bt_disconnect_a2dp(address: str) -> bool:
    """Ferme seulement le canal musique (A2DP) : le casque reste connecté.

    BlueZ libère alors le point d'entrée que ce casque occupait.
    """
    code, out, _ = await run("bluetoothctl", "disconnect", address, A2DP_SINK_UUID, timeout=15.0)
    return code == 0 and "successful" in out.lower()


async def bt_connected(address: str) -> bool | None:
    """Le casque est-il connecté en Bluetooth ? None si BlueZ ne répond pas.

    Sert à distinguer une vraie déconnexion d'un casque qui disparaît
    seulement de PipeWire (PipeWire qui redémarre, par exemple).
    """
    code, out, _ = await run("bluetoothctl", "info", address)
    if code == -1:
        return None
    m = re.search(r"Connected:\s*(yes|no)", out)
    return m is not None and m.group(1) == "yes"


# --------------------------------------------------------------------------
# Processus porteur de la sortie combinée
# --------------------------------------------------------------------------

class CombineProcess:
    """Le processus `pipewire -c couchaudio.conf` qui porte la sortie combinée.

    Tant qu'il tourne, la sortie « CouchAudio » existe. On l'arrête : elle
    disparaît, et le système revient à son état d'origine. Rien n'est écrit
    dans la configuration de SteamOS.

    Attention : si le serveur PipeWire redémarre (passage mode Jeu ↔ Bureau),
    le module se détruit mais le processus, lui, continue de tourner. Il faut
    donc surveiller la présence de la sortie, pas seulement celle du processus.
    """

    def __init__(self, conf_path: str, log_path: str):
        self.conf_path = conf_path
        self.log_path = log_path
        self._proc: asyncio.subprocess.Process | None = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    LOG_MAX_BYTES = 1_000_000

    async def start(self, conf_text: str) -> None:
        await self.stop()
        with open(self.conf_path, "w", encoding="utf-8") as f:
            f.write(conf_text)
        # Journal en mode ajout, mais remis à zéro au-delà de 1 Mo.
        try:
            too_big = os.path.getsize(self.log_path) > self.LOG_MAX_BYTES
        except OSError:
            too_big = False
        log = open(self.log_path, "wb" if too_big else "ab")
        try:
            self._proc = await asyncio.create_subprocess_exec(
                "pipewire", "-c", self.conf_path,
                stdin=asyncio.subprocess.DEVNULL, stdout=log, stderr=log,
                env=subprocess_env(),
            )
        finally:
            log.close()  # le processus fils garde sa propre copie du descripteur

    def kill_stale(self) -> int:
        """Tue un éventuel processus orphelin (Decky a planté, plugin rechargé…).

        On le reconnaît à sa ligne de commande, qui contient notre fichier de config.
        """
        killed = 0
        for pid in filter(str.isdigit, os.listdir("/proc")):
            if self._proc is not None and int(pid) == self._proc.pid:
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    args = f.read().split(b"\0")
            except OSError:
                continue
            if args and args[0].endswith(b"pipewire") and self.conf_path.encode() in args:
                try:
                    os.kill(int(pid), 15)
                    killed += 1
                except OSError:
                    pass
        return killed

    async def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.returncode is not None:
            return
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 3.0)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
