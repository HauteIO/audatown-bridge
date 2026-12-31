# SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from audatown import Audatown, AudatownError

TRACK = "a" * 32
SCOPE = {"sessionId": "11", "projectId": "22"}
CAPS = [
    "snapshot",
    "bind",
    "color",
    "mix",
    "viewport",
    "previewSplit",
    "applySplit",
    "undoSplit",
    "import",
    "render",
    "cancel",
    "job",
    "save",
]


def fixture(allowed=CAPS):
    calls = []
    row = {"id": "T1", "key": TRACK, "mono": True, "rate": 48000, "start": "0", "end": "96000"}
    state = {**SCOPE, "tracks": [row], "revision": "4", "detail": True}
    client = Audatown.__new__(Audatown)
    client._sid = None
    client._project = None
    client._connection = {}
    client.timeout = 6.0

    def send(_, method, params, timeout):
        calls.append((method, params))
        if method == "session.get":
            result = SCOPE
        elif method == "control.capabilities":
            result = {**SCOPE, "version": 1, "methods": CAPS, "allowed": allowed}
        elif method == "control.snapshot":
            result = {**state, "detail": params["detail"]}
        else:
            result = {**SCOPE, "revision": "5", "planId": "f" * 32, "undone": False}
        return {"ok": True, "data": result}

    client._wire = send
    controls = client.controls()
    return client, controls, calls, controls.snapshot()


class ControlTests(unittest.TestCase):
    def test_scoped_bind_and_mix(self):
        _, api, calls, state = fixture()
        api.bind(state, "T1", color="#aabbcc")
        api.set_color(state, TRACK, "#44AAFF")
        api.mix(state, TRACK, "solo", True)
        api.set_view(state, 1, 10.1)
        writes = calls[-4:]
        self.assertEqual(len({params["requestKey"] for _, params in writes}), 4)
        self.assertEqual(writes[0][1]["color"], "#AABBCC")
        for _, params in writes:
            self.assertEqual(params["expectedRevision"], "4")
            self.assertEqual(params["sessionId"], "11")
            self.assertEqual(params["projectId"], "22")

    def test_no_scope_repair_or_write_from_light_snapshot(self):
        _, api, calls, state = fixture()
        with self.assertRaisesRegex(AudatownError, "STALE_PROJECT"):
            api.bind({**state, "projectId": "23"}, "T1")
        with self.assertRaises(ValueError):
            api.mix(api.snapshot(detail=False), TRACK, "mute", False)
        self.assertEqual(calls[-1][0], "control.snapshot")

    def test_fail_closed_on_stale_or_ambiguous_keys(self):
        _, api, calls, state = fixture()
        for rows in [[], state["tracks"] * 2]:
            with self.assertRaisesRegex(AudatownError, "STALE_TRACK"):
                api.set_color({**state, "tracks": rows}, TRACK, "#44AAFF")
        self.assertEqual(calls[-1][0], "control.snapshot")

    def test_read_only(self):
        _, api, calls, state = fixture(["snapshot"])
        with self.assertRaisesRegex(AudatownError, "FORBIDDEN"):
            api.bind(state, "T1")
        self.assertEqual(calls[-1][0], "control.snapshot")

    def test_validation(self):
        _, api, calls, state = fixture()
        for frames in ([], [4, 3], [0], [1, 1], [True], [1.5], list(range(1, 260))):
            with self.assertRaises(ValueError):
                api.preview_split(state, TRACK, frames)
        for start, span in [(0, 0), (False, 1), (-1, 1), (float("nan"), 1), (1, float("inf"))]:
            with self.assertRaises(ValueError):
                api.set_view(state, start, span)
        with self.assertRaises(ValueError):
            api.bind(state, "T1", color="red")
        with self.assertRaises(ValueError):
            api.mix(state, TRACK, "gain", True)
        self.assertEqual(calls[-1][0], "control.snapshot")

    def test_split_reuses_only_reviewed_plan(self):
        _, api, calls, state = fixture()
        plan = api.preview_split(state, TRACK, [48000, 72000])
        applied = api.apply_split(plan)
        api.undo_split(applied)
        self.assertEqual(calls[-3][1]["frames"], ["48000", "72000"])
        self.assertEqual(calls[-2][1]["expectedRevision"], plan["revision"])
        self.assertEqual(calls[-1][1]["planId"], plan["planId"])
        self.assertNotEqual(calls[-2][1]["requestKey"], calls[-1][1]["requestKey"])

    def test_uncertain_edit_is_not_replayed(self):
        client, api, calls, state = fixture()

        def fail(*args):
            calls.append(args[1:3])
            raise TimeoutError

        client._wire = fail
        with self.assertRaisesRegex(AudatownError, "RESULT_UNKNOWN"):
            api.mix(state, TRACK, "mute", True)
        self.assertEqual(sum(m == "control.mix" for m, _ in calls), 1)

    def test_caf_keeps_order_and_requires_equal_length(self):
        _, api, calls, state = fixture()
        row = {"label": "Channel A", "color": "#00AAFF", "key": TRACK}
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / "source.caf"
            source.touch()
            with self.assertRaisesRegex(AudatownError, "DURATION"):
                api.render_caf(state, source, [row], frames=96001, rate=48000, output=d)
            with self.assertRaises(ValueError):
                api.render_caf(
                    state, source, [row, {**row, "label": "B"}], frames=96000, rate=48000, output=d
                )
            self.assertEqual(list(Path(d).iterdir()), [source])
            rendered = api.render_caf(state, source, [None, row], rate=48000, frames=96000, output=d)
            params = calls[-1][1]
            self.assertIsNone(params["layout"][0])
            self.assertEqual(params["layout"][1]["trackId"], "T1")
            self.assertNotIn("trackId", row)
            self.assertEqual(Path(rendered["output"]).parent.name, ".audiocontrol-" + params["requestKey"])

    def test_import_never_guesses_an_order(self):
        _, api, calls, state = fixture()
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / "media.audio"
            source.touch()
            row = {"label": "Channel B", "color": "#ABCDEF"}
            with self.assertRaises(ValueError):
                api.import_caf(state, source, [row, row], rate=48000, frames=42)
            api.import_caf(state, source, [row, None], rate=48000, frames=42)
            self.assertEqual(calls[-1][1]["layout"], [row, None])
            self.assertEqual(calls[-1][1]["frames"], "42")


if __name__ == "__main__":
    unittest.main()
