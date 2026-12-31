# SPDX-License-Identifier: GPL-3.0-only
import unittest
from pathlib import Path
from unittest.mock import patch

from audatown import Frame, Scene, ScenePlayer


def sample(seconds, epoch=1):
    return Frame("output_estimate", seconds * 1_000_000_000, "playing", 3, 7, 9, epoch)


def make(keys=None):
    if keys is None:
        keys = [[0, -1, 0, 0], [1, 1, 1, 1], [2, 0, 0, 0.5]]
    return Scene.from_dict(
        {"durationSeconds": 2, "objects": [{"label": "A", "color": "#0102ab", "keys": keys}]}
    )


class SceneTest(unittest.TestCase):
    def test_demo_positions(self):
        scene = Scene.load(Path(__file__).resolve().parents[1] / "ejemplos/escena.json")
        self.assertEqual(len(scene.objects), 3)
        self.assertEqual(scene.at(0), scene.at(16, repeat=True))
        self.assertEqual(scene.at_ns(2_000_000_000)[0], (-0.28, 0.72, 0.72))
        self.assertEqual(scene.at(4), scene.at(36, repeat=True))

    def test_interpolation(self):
        scene = make()
        self.assertEqual(scene.at(0.5), ((0.0, 0.5, 0.5),))
        self.assertEqual(scene.at(2.5), ((0, 0, 0.5),))
        self.assertEqual(scene.at(2.5, repeat=True), scene.at(0.5))

    def test_invalid_keyframes(self):
        for keys in (
            [],
            [[0, 0, 0, 0]],
            [[1, 0, 0, 0], [2, 0, 0, 0]],
            [[0, 0, 0, 0], [1, 0, 0, 0]],
            [[0, 0, 0, 0], [0, 0, 0, 0], [2, 0, 0, 0]],
            [[0, float("nan"), 0, 0], [2, 0, 0, 0]],
            [[0, 0, 0, -1], [2, 0, 0, 1]],
            [[0, 1.1, 0, 0], [2, 0, 0, 0]],
        ):
            with self.assertRaises(ValueError):
                make(keys)

    def test_hold_and_expire(self):
        player = ScenePlayer(make(), hold_ms=100)
        with patch(
            "audatown.scene.time.perf_counter_ns", side_effect=[0, 5_000_000, 99_000_000, 100_000_000]
        ):
            pose = player.update(sample(0))
            short = player.update(Frame("gap"))
            self.assertTrue(short.held)
            self.assertEqual(short.points, pose.points)
            self.assertFalse(short.reset_trails)
            self.assertTrue(player.update(Frame("busy")).held)
            self.assertIsNone(player.update(Frame("gap")))
        self.assertTrue(player.update(sample(1)).reset_trails)
        self.assertIsNone(player.update(Frame("offline")))

    def test_start_trim_end(self):
        player = ScenePlayer(make(), start=8)
        self.assertIsNone(player.update(sample(7)))
        self.assertEqual(player.update(sample(8)).points, make().at(0))
        self.assertFalse(player.update(sample(9)).reset_trails)
        self.assertTrue(player.update(sample(8, 2)).reset_trails)
        self.assertIsNotNone(player.update(sample(10)))
        self.assertIsNone(player.update(sample(11)))

    def test_loop_history_and_stop(self):
        player = ScenePlayer(make(), repeat=True)
        a = player.update(sample(1))
        self.assertTrue(player.update(sample(2)).reset_trails)
        self.assertEqual(a.points, player.update(sample(3)).points)
        self.assertTrue(player.update(sample(1, 2)).reset_trails)
        for q in ["recording", "no_project", "offline"]:
            self.assertIsNone(player.update(Frame(q)))
            self.assertTrue(player.update(sample(0)).reset_trails)
