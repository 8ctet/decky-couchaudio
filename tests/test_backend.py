# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 8ctet
"""Tests unitaires du backend (sans Decky, sans casque).

Lancer :  python3 -I tests/test_backend.py
"""

import asyncio
import atexit
import logging
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [os.path.join(ROOT, "py_modules"), ROOT]

# Faux module « decky » (fourni par Decky Loader sur le Deck), pour pouvoir
# importer main.py ici. emit() garde les évènements envoyés à l'interface.
_tmp = tempfile.mkdtemp(prefix="couchaudio-test-")
atexit.register(shutil.rmtree, _tmp, True)
decky = types.ModuleType("decky")
decky.logger = logging.getLogger("decky")
decky.DECKY_PLUGIN_SETTINGS_DIR = decky.DECKY_PLUGIN_RUNTIME_DIR = decky.DECKY_PLUGIN_LOG_DIR = _tmp
decky.events = []


async def _emit(event, *args):
    decky.events.append((event, *args))


decky.emit = _emit
sys.modules["decky"] = decky

from couchaudio import conf  # noqa: E402
from couchaudio import pipewire as pw  # noqa: E402
from couchaudio.pipewire import parse_dump, plan_codec_swap, profile_codec  # noqa: E402
from couchaudio import synctest  # noqa: E402
import main  # noqa: E402

BOSE = "00:11:22:33:44:55"  # adresses fictives
BUDS = "66:77:88:99:AA:BB"
COMBINE_ID = 70


def device(oid, address, name, active_index, active_name, with_a2dp=True):
    profiles = [{"index": 0, "name": "off", "description": "Off", "available": "yes"}]
    if with_a2dp:
        profiles += [
            {"index": 1, "name": "a2dp-sink-sbc", "available": "yes", "priority": 128,
             "description": "High Fidelity Playback (A2DP Sink, codec SBC)"},
            {"index": 3, "name": "a2dp-sink-sbc_xq", "available": "yes", "priority": 129,
             "description": "High Fidelity Playback (A2DP Sink, codec SBC-XQ)"},
            {"index": 2, "name": "a2dp-sink", "available": "yes", "priority": 130,
             "description": "High Fidelity Playback (A2DP Sink, codec AAC)"},
        ]
    profiles += [
        {"index": 327937, "name": "headset-head-unit", "description": "HSP/HFP", "available": "yes"},
        {"index": 4, "name": "bap-sink", "description": "LE Audio", "available": "no"},
    ]
    return {
        "id": oid, "type": "PipeWire:Interface:Device",
        "info": {
            "props": {"device.api": "bluez5", "api.bluez5.address": address,
                      "device.description": name, "media.class": "Audio/Device"},
            "params": {"EnumProfile": profiles,
                       "Profile": [{"index": active_index, "name": active_name}]},
        },
    }


def sink(oid, dev_id, address, codec, offset=None):
    params = {"Props": [{"volume": 1.0}]}
    if offset is not None:
        params["Props"].append({"latencyOffsetNsec": offset})
    return {
        "id": oid, "type": "PipeWire:Interface:Node",
        "info": {
            "props": {"media.class": "Audio/Sink", "device.id": dev_id,
                      "node.name": conf.default_sink_name(address),
                      "api.bluez5.codec": codec},
            "params": params,
        },
    }


# Situation inspirée du diagnostic du Deck : le Bose est passé en mode appel
# (HFP) et a perdu son canal A2DP ; les Buds sont en A2DP et reçoivent le son.
DUMP = [
    device(40, BOSE, "Bose QC45", 327937, "headset-head-unit", with_a2dp=False),
    device(41, BUDS, "Galaxy Buds3 Pro", 1, "a2dp-sink-sbc"),
    sink(60, 40, BOSE, "msbc"),
    sink(61, 41, BUDS, "sbc", offset=50_000_000),
    {"id": COMBINE_ID, "type": "PipeWire:Interface:Node",
     "info": {"props": {"media.class": "Audio/Sink", "node.name": conf.COMBINE_NODE_NAME}}},
    {"id": 71, "type": "PipeWire:Interface:Node",  # flux à la demande vivant
     "info": {"props": {"media.class": "Stream/Output/Audio",
                        "node.name": f"output.{conf.COMBINE_NODE_NAME}_{conf.stream_id(BUDS)}",
                        "combine.on-demand-id": conf.stream_id(BUDS)}}},
    {"id": 80, "type": "PipeWire:Interface:Node",  # sortie interne : ignorée
     "info": {"props": {"media.class": "Audio/Sink", "node.name": "alsa_output.speakers"}}},
    {"id": 31, "type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "default"},
     "metadata": [
         {"subject": 0, "key": "default.configured.audio.sink",
          "type": "Spa:String:JSON", "value": {"name": conf.COMBINE_NODE_NAME}},
         {"subject": COMBINE_ID, "key": conf.ON_DEMAND_PREFIX + conf.stream_id(BUDS),
          "type": "Spa:String:JSON", "value": conf.stream_value(conf.default_sink_name(BUDS))},
         # clé orpheline d'une ancienne sortie (id 999 n'existe plus)
         {"subject": 999, "key": conf.ON_DEMAND_PREFIX + "OLD",
          "type": "Spa:String:JSON", "value": '{"target.object": "x"}'},
     ]},
]


class ParseDumpTest(unittest.TestCase):
    def setUp(self):
        self.snap = parse_dump(DUMP)
        self.by_addr = {h.address: h for h in self.snap.headsets}

    def test_headsets_found_and_sorted(self):
        self.assertEqual([h.name for h in self.snap.headsets], ["Bose QC45", "Galaxy Buds3 Pro"])

    def test_sink_attached_to_device(self):
        buds = self.by_addr[BUDS]
        self.assertEqual((buds.node_id, buds.codec, buds.latency_offset_ns), (61, "sbc", 50_000_000))

    def test_music_vs_call_profile(self):
        self.assertFalse(self.by_addr[BOSE].music)   # HFP
        self.assertTrue(self.by_addr[BUDS].music)    # A2DP

    def test_only_music_profiles_offered(self):
        # « off », HFP, « bap-sink » indisponible et SBC-XQ (instable) sont exclus.
        self.assertEqual([p.name for p in self.by_addr[BUDS].profiles],
                         ["a2dp-sink-sbc", "a2dp-sink"])
        self.assertEqual(self.by_addr[BOSE].profiles, [])  # canal A2DP fermé

    def test_default_and_combine(self):
        self.assertEqual(self.snap.default_sink, conf.COMBINE_NODE_NAME)
        self.assertEqual(self.snap.combine_node_id, COMBINE_ID)

    def test_on_demand_streams(self):
        sid = conf.stream_id(BUDS)
        self.assertEqual(self.snap.on_demand[COMBINE_ID][sid]["target.object"], conf.default_sink_name(BUDS))
        self.assertEqual(self.snap.live_streams, {sid})
        self.assertEqual(self.snap.on_demand[999]["OLD"], {"target.object": "x"})  # JSON texte décodé
        self.assertNotIn(999, self.snap.object_ids)


class CodecTest(unittest.TestCase):
    def test_profile_codec(self):
        self.assertEqual(profile_codec("High Fidelity Playback (A2DP Sink, codec SBC-XQ)"), "sbc_xq")
        self.assertEqual(profile_codec("Headset Head Unit (HSP/HFP, codec LC3-SWB)"), "lc3_swb")
        self.assertIsNone(profile_codec("Auto: Prefer Quality (A2DP)"))

    def test_codec_in_use_by_other_headset(self):
        # Cas réel du Deck : Buds en SBC → le Bose ne peut pas prendre SBC.
        dump = [
            device(40, BOSE, "Bose QC45", 2, "a2dp-sink"),
            device(41, BUDS, "Galaxy Buds3 Pro", 1, "a2dp-sink-sbc"),
            sink(60, 40, BOSE, "aac"),
            sink(61, 41, BUDS, "sbc"),
        ]
        by = {h.address: h for h in parse_dump(dump).headsets}
        bose = {p.codec: (p.in_use_by, p.swappable) for p in by[BOSE].profiles}
        buds = {p.codec: (p.in_use_by, p.swappable) for p in by[BUDS].profiles}
        # Pris, mais échangeable : les Buds savent faire l'AAC du Bose.
        self.assertEqual(bose, {"sbc": ("Galaxy Buds3 Pro", True), "aac": (None, False)})
        self.assertEqual(buds, {"sbc": (None, False), "aac": ("Bose QC45", True)})

    def test_sbc_xq_holds_the_sbc_endpoint(self):
        # Casque resté en SBC-XQ (ancienne version) : SBC est pris pour l'autre.
        dump = [
            device(40, BOSE, "Bose QC45", 2, "a2dp-sink"),
            device(41, BUDS, "Galaxy Buds3 Pro", 3, "a2dp-sink-sbc_xq"),
            sink(60, 40, BOSE, "aac"),
            sink(61, 41, BUDS, "sbc_xq"),
        ]
        by = {h.address: h for h in parse_dump(dump).headsets}
        self.assertEqual(by[BUDS].endpoint, "sbc")
        self.assertEqual({p.codec: p.in_use_by for p in by[BOSE].profiles},
                         {"sbc": "Galaxy Buds3 Pro", "aac": None})

    def test_swap_plan(self):
        dump = [
            device(40, BOSE, "Bose QC45", 2, "a2dp-sink"),
            device(41, BUDS, "Galaxy Buds3 Pro", 1, "a2dp-sink-sbc"),
            sink(60, 40, BOSE, "aac"),
            sink(61, 41, BUDS, "sbc"),
        ]
        snap = parse_dump(dump)
        plan = plan_codec_swap(snap, BOSE, 1)          # le Bose veut SBC
        self.assertEqual((plan.me.address, plan.want.codec), (BOSE, "sbc"))
        self.assertEqual((plan.other.address, plan.other_target.codec), (BUDS, "aac"))
        self.assertIsNone(plan_codec_swap(snap, BOSE, 2))  # AAC : déjà le sien

    def test_no_swap_with_sbc_only_headset(self):
        # Un casque qui ne connaît que SBC ne peut pas prendre l'AAC du Bose.
        sbc_only = device(41, BUDS, "Vieux casque", 1, "a2dp-sink-sbc")
        sbc_only["info"]["params"]["EnumProfile"] = [
            p for p in sbc_only["info"]["params"]["EnumProfile"] if p["name"] != "a2dp-sink"]
        snap = parse_dump([device(40, BOSE, "Bose QC45", 2, "a2dp-sink"), sbc_only,
                           sink(60, 40, BOSE, "aac"), sink(61, 41, BUDS, "sbc")])
        bose = {h.address: h for h in snap.headsets}[BOSE]
        self.assertEqual([(p.codec, p.in_use_by, p.swappable) for p in bose.profiles],
                         [("sbc", "Vieux casque", False), ("aac", None, False)])
        self.assertIsNone(plan_codec_swap(snap, BOSE, 1))

    def test_reported_latency(self):
        # Valeurs relevées sur le Deck : Buds 262 854 166 ns ; Bose 228 999 999 ns
        # dont +40 ms de correction → le Bose annonce 189 ms.
        def port(oid, node, ns):
            return {"id": oid, "type": "PipeWire:Interface:Port",
                    "info": {"direction": "input", "props": {"node.id": node, "port.name": "playback_FL"},
                             "params": {"Latency": [
                                 {"direction": "Input", "minQuantum": 0.0, "minRate": 0, "minNs": ns},
                                 {"direction": "Output", "minQuantum": 0.0, "minRate": 1113, "minNs": 0}]}}}
        dump = [
            device(40, BOSE, "Bose QC45", 2, "a2dp-sink"),
            device(41, BUDS, "Galaxy Buds3 Pro", 1, "a2dp-sink-sbc"),
            sink(60, 40, BOSE, "aac", offset=40_000_000),
            sink(61, 41, BUDS, "sbc", offset=0),
            port(90, 60, 228_999_999),
            port(91, 61, 262_854_166),
        ]
        by = {h.address: h for h in parse_dump(dump).headsets}
        self.assertEqual((by[BUDS].latency_ms, by[BOSE].latency_ms), (263, 189))


# --------------------------------------------------------------------------
# Plugin (main.py) avec un faux monde Bluetooth
# --------------------------------------------------------------------------

class FakeBluetooth:
    """Imite les règles de BlueZ et PipeWire vues sur le Deck.

    - un point d'entrée (sbc, aac) ne sert qu'à un casque à la fois ;
    - changer de profil vers un codec occupé échoue EN SILENCE (pw-cli
      répond OK, PipeWire écrit juste « endpoint … in use » dans le journal) ;
    - à la reconnexion A2DP, BlueZ prend le premier point d'entrée libre.
    """

    PROFILES = {131073: ("a2dp-sink-sbc", "sbc"), 131076: ("a2dp-sink", "aac")}

    def __init__(self, codecs):
        self.codec = dict(codecs)          # adresse -> codec, None = A2DP fermé
        self.ids = {BOSE: 40, BUDS: 41}
        self.names = {BOSE: "Bose QC45", BUDS: "Galaxy Buds3 Pro"}
        self.connected = {a: True for a in codecs}

    def _holder(self, codec, me):
        return next((a for a, c in self.codec.items() if a != me and c == codec), None)

    def dump(self):
        out = []
        for address, codec in self.codec.items():
            if not self.connected[address]:
                continue
            dev_id = self.ids[address]
            profiles = [{"index": 0, "name": "off", "description": "Off"}]
            if codec is not None:
                profiles += [{"index": i, "name": n, "available": "yes",
                              "description": f"High Fidelity Playback (A2DP Sink, codec {c.upper()})"}
                             for i, (n, c) in self.PROFILES.items()]
            active = next(((i, n) for i, (n, c) in self.PROFILES.items() if c == codec),
                          (327937, "headset-head-unit"))
            dev = device(dev_id, address, self.names[address], *active)
            dev["info"]["params"]["EnumProfile"] = profiles
            out.append(dev)
            if codec is not None:
                out.append(sink(dev_id + 20, dev_id, address, codec))
        return out

    # Remplaçants des fonctions de couchaudio.pipewire
    async def snapshot(self):
        return parse_dump(self.dump())

    async def set_profile(self, device_id, index):
        address = next(a for a, i in self.ids.items() if i == device_id)
        codec = self.PROFILES[index][1]
        if self.codec[address] is not None and self._holder(codec, address) is None:
            self.codec[address] = codec
        return True

    async def bt_disconnect_a2dp(self, address):
        self.codec[address] = None
        return True

    async def bt_connect_a2dp(self, address):
        free = [c for c in ("aac", "sbc") if self._holder(c, address) is None]
        self.codec[address] = free[0] if free else None
        return bool(free)

    async def bt_connected(self, address):
        return self.connected[address]


class PluginTest(unittest.TestCase):
    def setUp(self):
        self.bt = FakeBluetooth({BOSE: "aac", BUDS: "sbc"})
        for name in ("snapshot", "set_profile", "bt_disconnect_a2dp", "bt_connect_a2dp", "bt_connected"):
            patcher = mock.patch.object(pw, name, getattr(self.bt, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.loop = asyncio.new_event_loop()
        self.addCleanup(self.loop.close)
        self.plugin = main.Plugin()
        self.loop.run_until_complete(self._init())
        decky.events.clear()

    async def _init(self):
        self.plugin._init_state()   # dans la boucle : asyncio.Lock() s'y rattache
        self.plugin.settings.update(enabled=False, selected=[], profiles={})

    def run_async(self, coro):
        return self.loop.run_until_complete(coro)

    def test_two_headsets_max(self):
        self.assertEqual(main.MAX_HEADSETS, 2)
        self.run_async(self.plugin.set_selected(BOSE, True))
        self.run_async(self.plugin.set_selected(BUDS, True))
        state = self.run_async(self.plugin.set_selected("11:22:33:44:55:66", True))
        self.assertEqual(state["selected"], [BOSE, BUDS])
        self.assertEqual(state["max_headsets"], 2)

    def test_codec_swap(self):
        # Le Bose (AAC) demande SBC, occupé par les Buds : les deux échangent.
        self.run_async(self.plugin.set_profile(BOSE, 131073))
        self.assertEqual(self.plugin.notes, {BOSE: "codec_swap", BUDS: "codec_swap"})
        self.run_async(self.plugin.swap_task)
        self.assertEqual(self.bt.codec, {BOSE: "sbc", BUDS: "aac"})
        self.assertEqual(self.plugin.notes, {})
        self.assertIsNone(self.plugin.last_error)
        self.assertEqual(self.plugin.settings["profiles"], {BOSE: "a2dp-sink-sbc", BUDS: "a2dp-sink"})

    def test_codec_swap_failure_reconnects(self):
        # Les Buds refusent de changer de codec : l'échange échoue, mais le
        # Bose doit retrouver son canal musique (et son AAC).
        async def stuck(device_id, index):
            return True
        with mock.patch.object(pw, "set_profile", stuck), mock.patch.object(main, "SWAP_STEP_TIMEOUT", 1.0):
            self.run_async(self.plugin.set_profile(BOSE, 131073))
            self.run_async(self.plugin.swap_task)
        self.assertEqual(self.bt.codec, {BOSE: "aac", BUDS: "sbc"})
        self.assertEqual(self.plugin.last_error, {"code": "swap_failed", "detail": "Bose QC45"})

    def test_auto_off_when_a_headset_disconnects(self):
        p = self.plugin
        p.settings.update(enabled=True, selected=[BOSE, BUDS], names={BOSE: "Bose QC45"})
        p._deactivate = mock.AsyncMock()
        snap = self.run_async(pw.snapshot())
        self.assertFalse(self.run_async(p._check_lost_headsets(snap)))

        # PipeWire redémarre : plus aucun casque dans pw-dump, mais BlueZ
        # les dit toujours connectés → on ne coupe rien.
        empty = parse_dump([])
        self.assertFalse(self.run_async(p._check_lost_headsets(empty)))
        self.assertTrue(p.settings["enabled"])

        # Le Bose s'éteint vraiment → CouchAudio se désactive et prévient.
        self.bt.connected[BOSE] = False
        snap = self.run_async(pw.snapshot())
        self.assertTrue(self.run_async(p._check_lost_headsets(snap)))
        self.assertFalse(p.settings["enabled"])
        self.assertEqual(p.auto_off, "Bose QC45")
        self.assertEqual(decky.events, [("auto_off", "Bose QC45")])
        p._deactivate.assert_awaited_once()

    def test_absent_at_activation_is_not_a_disconnection(self):
        # Casque coché mais éteint dès le départ : pas de désactivation.
        p = self.plugin
        p.settings.update(enabled=True, selected=[BOSE, BUDS])
        self.bt.connected[BOSE] = False
        snap = self.run_async(pw.snapshot())
        self.assertFalse(self.run_async(p._check_lost_headsets(snap)))
        self.assertTrue(p.settings["enabled"])


class SyncTestSound(unittest.TestCase):
    def test_wav(self):
        import tempfile
        import wave
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.wav")
            synctest.write_wav(path)
            with wave.open(path) as w:
                self.assertEqual((w.getnchannels(), w.getframerate()), (2, 48000))
                self.assertEqual(w.getnframes(), 48000 * synctest.DURATION_S)
                frames = w.readframes(w.getnframes())
        # Pas de saturation, et un clic par demi-seconde.
        import array
        samples = array.array("h", frames)
        self.assertLess(max(abs(x) for x in samples), 32767 * 0.31)
        period = int(48000 * synctest.PERIOD_S) * 2
        clicks = sum(1 for i in range(0, len(samples), period) if any(samples[i:i + 200]))
        self.assertEqual(clicks, synctest.DURATION_S / synctest.PERIOD_S)


class ConfTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(conf.stream_id("aa:bb:cc:dd:ee:ff"), "AA_BB_CC_DD_EE_FF")
        self.assertEqual(conf.default_sink_name("aa:bb:cc:dd:ee:ff"), "bluez_output.AA_BB_CC_DD_EE_FF.1")

    def test_stream_never_falls_back(self):
        self.assertIs(conf.stream_value("x")["node.dont-fallback"], True)

    def test_film_vs_game(self):
        film = conf.build_conf(conf.MODE_FILM)
        game = conf.build_conf(conf.MODE_GAME)
        self.assertIn("combine.latency-compensate = true", film)
        self.assertIn("combine.latency-compensate = false", game)
        self.assertIn('"256/48000"', game)

    def test_on_demand_config(self):
        text = conf.build_conf(conf.MODE_FILM)
        self.assertIn("combine.on-demand-streams = true", text)
        self.assertIn("stream.rules = [ ]", text)            # sinon : toutes les sorties
        self.assertIn("libpipewire-module-metadata", text)   # sinon : plantage

    def test_refuses_unknown_mode(self):
        with self.assertRaises(ValueError):
            conf.build_conf("karaoke")


class TranslationTest(unittest.TestCase):
    """Les codes envoyés par Python doivent exister dans src/i18n.ts.

    Python et TypeScript ne se « voient » pas : aucun compilateur ne peut
    vérifier ce lien, alors on lit les deux fichiers et on compare.
    """

    def test_backend_codes_are_translated(self):
        import re
        def read(*parts):
            with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
                return f.read()
        main_py, i18n = read("main.py"), read("src", "i18n.ts")

        errors = set(re.findall(r'_err\("(\w+)"', main_py))
        notes = set(re.findall(r'self\.notes\[[^\]]+\] = "(\w+)"', main_py))
        self.assertTrue(errors and notes, "aucun code trouvé : le motif de recherche est à revoir")

        cut = i18n.index("const FR")
        for part in (i18n[:cut], i18n[cut:]):  # bloc EN, puis bloc FR
            lang_keys = re.findall(r'^\s*"?([\w.]+)"?\s*:', part, flags=re.M)
            for code in errors:
                self.assertIn(f"error.{code}", lang_keys)
            for code in notes:
                self.assertIn(f"note.{code}", lang_keys)


if __name__ == "__main__":
    unittest.main(verbosity=2)
