# SPDX-License-Identifier: GPL-3.0-only
import json
import struct
import tempfile
import unittest
from pathlib import Path

from audatown.adm_osc import AdmOsc
from audatown.omniphony import Omniphony
from audatown.spatial import SpatialScene
from audatown.viewer import _endpoint


class SpatialTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "test.acscene"
        self.key = "a" * 32
        self.other = "b" * 32
        self.rows = [
            {"id": uid, "label": "ID: " + uid, "color": "#77EFEE", "count": 4} for uid in ("10", "15")
        ]
        self.header = {
            "version": 1,
            "coordinates": "ADM",
            "interpolation": "guarded",
            "rate": 1000,
            "duration": 2500,
            "objects": self.rows,
        }
        self.points = [(0, 0, 0, 0), (500, 0.1, 0, 0), (800, -0.65, 0.25, 0), (2400, -0.60, 0.25, 0)]
        self.write()

    def write(self):
        raw = json.dumps(self.header).encode()
        body = b"".join(struct.pack("<Qfff", *p) for p in self.points)
        self.file.write_bytes(b"ACSCENE1" + struct.pack("<I", len(raw)) + raw + body * 2)

    def test_interpolation(self):
        with SpatialScene(self.file, preview_all=True) as scene:

            def at(ms):
                return scene.frame(ms * 1_000_000)["objects"]

            self.assertAlmostEqual(at(250)[0]["xyz"][0], 0.05)
            self.assertAlmostEqual(at(700)[0]["xyz"][0], 0.1)
            self.assertAlmostEqual(at(1600)[0]["xyz"][0], -0.65)
            self.assertEqual(at(-1), [])
            self.assertEqual(at(2501), [])
            self.assertEqual(scene.frame(2_750_000_000, repeat=True)["objects"], at(250))
        with self.assertRaises(ValueError):
            scene.frame(0)

    def test_activity_and_track_identity(self):
        self.rows[0].update(key=self.key, active=[[0, 500], [1000, 2000]])
        self.rows[1].update(key=self.other)
        self.write()
        first = {"key": self.key, "mute": False, "solo": False, "peak": -18, "rms": -23}
        second = {"key": self.other, "mute": False, "solo": False}
        with SpatialScene(self.file) as scene:

            def ids(ms=250):
                return [p["id"] for p in scene.frame(ms * 1_000_000)["objects"]]

            self.assertEqual(ids(), [])
            scene.update_mix([second, first])
            self.assertEqual(scene.matched, 2)
            self.assertEqual(ids(), ["10", "15"])
            self.assertEqual(ids(500), ["15"])
            self.assertEqual(ids(1000), ["10", "15"])
            a = scene.frame(0)["objects"][0]
            self.assertNotIn("key", a)
            self.assertEqual((a["peakDbfs"], a["rmsDbfs"]), (-18, -23))
            scene.update_mix([first, first, second])
            self.assertEqual(ids(), ["15"])
            self.assertEqual(scene.matched, 1)
            scene.update_mix([{**second, "mute": True}, first])
            self.assertEqual(ids(), ["10"])
            scene.update_mix([second, {**first, "solo": True}])
            self.assertEqual(ids(), ["10"])
            scene.update_mix([{**second, "solo": True, "mute": True}, first])
            self.assertEqual(ids(), [])

    def test_requires_explicit_preview(self):
        with self.assertRaises(ValueError):
            SpatialScene(self.file)
        for binds in ({"10": self.key, "15": self.key}, {"3": self.key}, {"10": "bad"}):
            with self.assertRaises(ValueError):
                SpatialScene(self.file, bindings=binds)
        with SpatialScene(self.file, bindings={"10": self.key}, preview_all=True) as scene:
            self.assertEqual([o["id"] for o in scene.frame(0)["objects"]], ["15"])

    def test_rejects_malformed(self):
        base = self.file.read_bytes()
        for data in (base[:-1], base + b"\0", base[:11], b"ACSCENE1" + struct.pack("<I", 2) + b"{}"):
            self.file.write_bytes(data)
            with self.assertRaises(ValueError):
                SpatialScene(self.file, preview_all=True)
        for row in ((500, 0.1, 0.1, 0.1), (700, 0, float("nan"), 0), (900, 2, 0, 0), (2700, 0, 0, 0)):
            self.points[2] = row
            self.write()
            with self.assertRaises(ValueError):
                SpatialScene(self.file, preview_all=True)

    def test_json(self):
        p = self.file.with_suffix(".json")
        row = {"label": "Voz", "color": "#12ab34", "id": "11", "keys": [[0, 0, 0, 0], [1, 1, 1, 1]]}
        p.write_text(json.dumps({"durationSeconds": 1, "objects": [row]}))
        with SpatialScene(p, preview_all=True) as scene:
            self.assertEqual(tuple(scene.frame(500000000)["objects"][0]["xyz"]), (0.5, 0.5, 0.5))

    def test_protocols(self):
        adm = AdmOsc(["10", "15"])
        omni = Omniphony()
        with SpatialScene(self.file, preview_all=True) as scene:
            a = scene.frame(0)
            b = scene.frame(500000000)

            def generation(frame):
                (packet,) = omni.packets(frame)
                self.assertEqual(packet[:8], b"#bundle\0")
                self.assertIn(b"ID: 15\0", packet)
                self.assertIn(b"/omniphony/object/0/xyz\0", packet)
                head = packet.index(b",hhii\0") + 8
                sample, gen, nslots, mode = struct.unpack_from(">qqii", packet, head)
                self.assertEqual((sample, nslots, mode), (int(frame["sample"]), len(frame["objects"]), 0))
                return gen

            self.assertEqual(generation(a), generation(b))
            self.assertGreater(generation(a), 1)
            before = generation(b)
            b["objects"].pop(0)
            self.assertGreater(generation(b), before)
            self.assertNotIn(b"/adm/obj/10/xyz", adm.packet(b))
            self.assertIn(b"/adm/obj/15/xyz", adm.packet(b))
            self.assertIn(b"/adm/obj/10/mute", adm.packet(b))
            self.assertNotIn(b"/xyz", adm.clear())
            self.assertNotIn(b"/object/0", omni.clear())
        with self.assertRaises(ValueError):
            AdmOsc(["0", "Left"])
        self.assertEqual(AdmOsc(["0", "Left"], first=1).mapping, {"0": 1, "Left": 2})

    def test_pairing_is_scoped(self):
        for url in ("ws://localhost:8765", "ws://127.0.0.1/", "wss://remote.example"):
            _endpoint(url)
        for url in (
            "ws://remote.example",
            "ws://user@localhost/",
            "https://localhost/",
            "ws://localhost/test",
            "ws://localhost/?secret",
            "ws://localhost/#data",
        ):
            with self.assertRaises(ValueError):
                _endpoint(url)
