# SPDX-License-Identifier: GPL-3.0-only
import unittest

from audatown import Frame, FrameRate, SyncProfile, calibrate
from audatown.timecode import RATES


class TimecodeTests(unittest.TestCase):
    def test_roundtrip(self):
        for name, spec in RATES.items():
            rate = FrameRate.parse(name)
            self.assertEqual(rate, FrameRate(*spec))
            for index in (
                0,
                1,
                23,
                24,
                25,
                29,
                59,
                1799,
                1800,
                17982,
                107892,
                2589408,
                6_000_001,
                345_678_910,
                123_456_789_012,
            ):
                ns = rate.ns_at_frame(index)
                self.assertEqual(rate.frame_at_ns(ns), index)
                if ns:
                    self.assertEqual(rate.frame_at_ns(ns - 1), index - 1)
                self.assertEqual(rate.parse_timecode(rate.format(index)), index % rate.frames_per_day)

    def test_minute_transitions(self):
        for name, drop in (("30000/1001 DF", 2), ("59.94 DF", 4)):
            rate = FrameRate.parse(name)
            for minute in range(24 * 60):
                hh, mm = divmod(minute, 60)
                next_label = 0 if mm % 10 == 0 else drop
                label = f"{hh:02}:{mm:02}:00;{next_label:02}"
                first = rate.parse_timecode(label)
                self.assertEqual(rate.format(first), label)
                if first:
                    self.assertTrue(rate.format(first - 1).endswith(f":59;{rate.nominal - 1:02}"))
                if next_label:
                    with self.assertRaises(ValueError):
                        rate.parse_timecode(f"{hh:02}:{mm:02}:00;00")

    def test_invalid_rate(self):
        for value in ("", "24df", "23.976df", "50df", "120"):
            with self.assertRaises(ValueError):
                FrameRate.parse(value)
        for tc in ("00:01:00;00", "24:00:00:00", "00:60:00:00", "00:00:00:25", "0:0:0:0"):
            with self.assertRaises(ValueError):
                FrameRate(25).parse_timecode(tc)

    def test_profile(self):
        sample = Frame("cursor", 1_000_000_000)
        profile = SyncProfile(FrameRate(25), 15.0, -100_000_000, 90000)
        self.assertEqual(profile.project(sample), (22, "01:00:00:22"))
        self.assertIsNone(profile.project(Frame("gap")))
        self.assertIsNone(profile.project(Frame("cursor", 0)))
        self.assertEqual(calibrate([20, 10, 15, 14, 640]), {"leadMs": 15, "madMs": 5})
        with self.assertRaises(ValueError):
            calibrate([1, 2, float("nan")])
