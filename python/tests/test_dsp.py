# SPDX-License-Identifier: GPL-3.0-only
import importlib.util
import unittest

AUDIO = all(importlib.util.find_spec(m) for m in ("numpy", "scipy", "webrtcvad", "pyloudnorm"))
if AUDIO:
    import numpy as np

    from audatown.dsp import AudioBlock


@unittest.skipUnless(AUDIO, "optional audio dependencies")
class DspTests(unittest.TestCase):
    def setUp(self):
        self.rate = 48000
        self.noise = AudioBlock(self.rate, np.random.default_rng(108).uniform(-0.2, 0.2, self.rate))
        self.silent = AudioBlock(self.rate, np.zeros(self.rate))

    def test_silence(self):
        self.assertIsNone(self.silent.analyze()["lufs"])
        self.assertIsNone(self.silent.analyze()["peakDbfs"])
        self.assertEqual(self.silent.detect_dialogue(), [])
        self.assertEqual(self.silent.silence_regions(), [(0, self.rate)])
        self.assertIsNone(AudioBlock(self.rate, [0.1] * 100).lufs())
        with self.assertRaises(ValueError):
            self.silent.match_loudness(self.noise)

    def test_meter(self):
        t = np.arange(self.rate * 2) / self.rate
        sine = AudioBlock(self.rate, np.sin(2 * np.pi * 1000 * t) * 0.1)
        level = sine.analyze()
        self.assertAlmostEqual(level["peakDbfs"], -20, places=4)
        self.assertAlmostEqual(level["rmsDbfs"], -23.0103, places=3)
        self.assertAlmostEqual(level["lufs"], -23, delta=0.1)
        matched, details = sine.gain(-8).match_loudness(sine)
        self.assertAlmostEqual(matched.lufs(), level["lufs"], places=3)
        self.assertAlmostEqual(details["gainDb"], 8, places=3)
        self.assertFalse(details["limited"])

    def test_ceiling(self):
        result, details = self.noise.gain(-20).match_loudness(self.noise, ceiling_dbfs=-18, max_gain_db=30)
        self.assertTrue(details["limited"])
        self.assertAlmostEqual(result.analyze()["peakDbfs"], -18, places=3)

    def test_correlation(self):
        for lag in (-97, 0, 237):
            donor = self.noise.shift(lag).gain(-3)
            result = self.noise.compare(donor, max_lag=2400)
            self.assertEqual(result["lagFrames"], lag)
            self.assertTrue(result["reliable"])
            matched = self.noise.align(donor, max_lag=2400)
            np.testing.assert_array_equal(matched.data[:, 300:-300], self.noise.gain(-3).data[:, 300:-300])
        with self.assertRaises(ValueError):
            self.noise.align(self.silent, max_lag=1000)
        tone = AudioBlock(self.rate, np.sin(2 * np.pi * 1000 * np.arange(self.rate) / self.rate))
        self.assertFalse(tone.compare(tone, max_lag=2400)["reliable"])

    def test_envelope(self):
        result = self.noise.compare(self.noise.shift(480), max_lag=4800, envelope=True)
        self.assertEqual(result["lagFrames"], 480)
        self.assertEqual(result["resolutionFrames"], 240)

    def test_linked_compressor(self):
        pair = AudioBlock(self.rate, np.concatenate([self.noise.data, -self.noise.data * 0.25]))
        out = pair.compressor(-40, 4)
        self.assertEqual(pair.data.shape, out.data.shape)
        np.testing.assert_array_equal(out.data[0] * -0.25, out.data[1])
        self.assertLess(out.analyze()["rmsDbfs"], pair.analyze()["rmsDbfs"])
        np.testing.assert_array_equal(pair.compressor(ratio=1).data, pair.data)

    def test_boundaries(self):
        block = self.noise.normalize().fade(fade_in=100, fade_out=100)
        self.assertEqual(block.frames, self.rate)
        self.assertEqual(block.data[0, 0], 0)
        self.assertEqual(block.data[0, -1], 0)
        self.assertAlmostEqual(block.analyze()["peakDbfs"], -1.0, delta=0.01)
        with self.assertRaises(ValueError):
            block.data[0, 0] = 1.0
        with self.assertRaises(ValueError):
            self.noise.fade(fade_in=self.rate, fade_out=1)
        with self.assertRaises(ValueError):
            self.noise.shift(self.rate)
        with self.assertRaises(ValueError):
            self.noise.gain(float("nan"))
        for bad in ([], [float("inf")], [[1], [1], [1]]):
            with self.assertRaises(ValueError):
                AudioBlock(48000, bad)
        uneven = AudioBlock(44100, np.r_[np.zeros(44100), np.ones(44100), np.zeros(21005)])
        self.assertEqual(uneven.silence_regions(), [(0, 44100), (88200, uneven.frames)])
