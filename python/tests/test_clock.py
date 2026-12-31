# SPDX-License-Identifier: GPL-3.0-only
"""Datos sintéticos de la ABI. Ninguna prueba usa la sesión del usuario."""

import os
import random
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audatown import Clock, Frame
from audatown._timeline import _HEADER, _SIZE_HEADER, _SLOT, SIZE, decode
from audatown.clock import _native

SID = 2**64 - 17
PID = 2**63 + 13


def row(
    *,
    sequence=6,
    epoch=9,
    start=990,
    end=1010,
    first=100_000_000,
    last=120_000_000,
    flags=3,
    state=1,
    rate=48000,
    count=480,
):
    return _SLOT.pack(
        144,
        flags,
        SID,
        PID,
        2,
        sequence,
        epoch,
        start,
        end,
        1000,
        first,
        last,
        3_000_000,
        18_000_000,
        22_000_000,
        44100,
        rate,
        0,
        state,
        count,
    )


def ring(*rows, nxt=1, heartbeat=1000, project=PID):
    buf = bytearray(SIZE)
    _HEADER.pack_into(buf, 0, *_SIZE_HEADER, len(rows), nxt, 1, SID, project, heartbeat, 1000)
    for i, record in enumerate(reversed(rows)):
        offset = 64 + 144 * ((nxt - 1 - i) & 255)
        buf[offset : offset + 144] = record
    return bytes(buf)


def read(buf, target=1000):
    return decode(buf, SID, 1000, 1000, target)


class TimelineTest(unittest.TestCase):
    def test_intervals(self):
        buf = ring(row(flags=7))
        self.assertIsNone(read(buf, 989).seconds)
        self.assertEqual(read(buf, 990).seconds, 0.1)
        self.assertEqual(read(buf, 1010).quality, "gap")
        f = read(buf)
        self.assertEqual(f.time_ns, 110_000_000)
        self.assertEqual(f.segment, (SID, PID, 2, 9))
        self.assertEqual(f.loop_ns, (3_000_000, 18_000_000))
        self.assertEqual(f.sample_index(48000), 5280)
        self.assertEqual((f.device_rate_hz, f.project_rate_hz, f.latency_ns), (48000, 44100, 22_000_000))

    def test_zero_and_negative(self):
        self.assertEqual(read(ring(row(first=-2, last=-1))).time_ns, -2)
        self.assertEqual(read(ring(row(first=-1, last=1))).time_ns, 0)
        self.assertEqual(read(ring(row(first=2**63 - 1, last=-(2**63)))).time_ns, -1)
        self.assertIsNone(Frame("gap").sample_index(48000))
        with self.assertRaises(ValueError):
            Frame("gap").sample_index(0)

    def test_stopped_pause_play_and_recording(self):
        for state, name in ((0, "stopped"), (2, "paused")):
            f = read(ring(row(flags=1, state=state, first=0)))
            self.assertEqual((f.quality, f.state, f.seconds), ("cursor", name, 0.0))
        for state, quality in ((1, "gap"), (3, "recording"), (4, "gap")):
            f = read(ring(row(flags=1, state=state)))
            self.assertEqual(f.quality, quality)
            self.assertIsNone(f.seconds)
        self.assertEqual(read(ring(row(flags=1, state=0, start=1001))).quality, "gap")
        self.assertEqual(read(ring(row(flags=1, state=2, start=749))).quality, "gap")

    def test_latest_interval_and_cut(self):
        buf = ring(row(), row(sequence=7, epoch=10, start=1000, first=0, last=10_000_000, flags=11))
        before = read(buf, 999)
        after = read(buf)
        self.assertEqual((before.time_ns, after.time_ns), (109_000_000, 0))
        self.assertTrue(after.discontinuous_from(before))
        self.assertFalse(after.discontinuous_from(after))
        self.assertFalse(Frame("gap").discontinuous_from(after))
        self.assertTrue(after.discontinuous_from(None))
        self.assertTrue(after._replace(stream_id=4).discontinuous_from(after))
        self.assertTrue(after._replace(project_id=5).discontinuous_from(after))
        self.assertTrue(after._replace(sequence=8, flags=16).discontinuous_from(after))

    def test_tied_intervals_and_ring_wraparound(self):
        f = read(ring(row(), row(sequence=7, first=0, last=0), nxt=0))
        self.assertEqual(f.time_ns, 0)
        self.assertEqual(f.sequence, 7)

    def test_never_fills_a_gap_with_a_playing_cursor(self):
        f = read(ring(row(end=998), row(sequence=7, state=1, flags=1), row(sequence=8, start=1005)))
        self.assertEqual(f.quality, "gap")
        for r in (row(flags=0), row(count=0), row(rate=0), row(rate=float("nan")), row(end=989)):
            self.assertEqual(read(ring(r)).quality, "gap")

    def test_freshness_and_malformed_abi(self):
        initial = ring(row())
        self.assertEqual(read(initial[:-1]).quality, "offline")
        self.assertEqual(read(ring()).quality, "no_project")
        self.assertEqual(read(ring(project=0)).quality, "no_project")
        self.assertEqual(read(ring(row(), heartbeat=750)).quality, "output_estimate")
        for index, value in (
            (0, 0),
            (4, 0),
            (8, 0),
            (12, 143),
            (16, 257),
            (20, 257),
            (24, 256),
            (28, 0),
            (32, 9),
            (48, 749),
            (48, 1001),
            (56, 44),
            (64, 143),
            (72, 9),
            (80, 9),
            (96, 0),
            (112, 0),
            (128, 8),
            (200, 7),
        ):
            b = bytearray(initial)
            struct.pack_into("<I", b, index, value)
            self.assertEqual(read(bytes(b)).quality, "offline", f"offset {index}")

    @unittest.skipUnless(
        os.name == "nt" and Path(__file__).resolve().parents[1].joinpath("audatown/_scan.dll").exists(),
        "Opcional en Windows x64",
    )
    def test_compare_scanners(self):
        scan = _native()
        rng = random.Random(31017)
        cases = [
            ring(row()),
            ring(row(flags=1, state=0)),
            ring(row(rate=float("nan"))),
            ring(row(state=6)),
            ring(row(flags=1, state=3)),
            ring(*[row(sequence=i + 1) for i in range(256)]),
        ]
        for _ in range(300):
            rows = []
            for j in range(rng.randrange(1, 38)):
                start = rng.randrange(870, 1150)
                state = rng.choice([1, 1, 1, 1, 1, 0, 2, 3])
                rows.append(
                    row(
                        sequence=j + 1,
                        epoch=j // 6 + 1,
                        start=start,
                        end=start + rng.randrange(1, 70),
                        first=rng.randrange(0, 20_000_000),
                        state=state,
                        flags=(3 if state == 1 else 1) | rng.choice([8, 4, 0]),
                    )
                )
            cases.append(ring(*rows, nxt=rng.randrange(256)))
        for b in cases:
            for t in (958, 1000, 1010, 1049):
                self.assertEqual(read(b, t), decode(b, SID, 1000, 1000, t, selector=scan))


@unittest.skipUnless(os.name == "nt", "La memoria compartida requiere Windows x64")
class LocalClockTest(unittest.TestCase):
    def test_offline_context_and_guards(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ejemplo.clock"
            with Clock(path, backend="python") as c:
                self.assertEqual(c.sample().quality, "offline")
                self.assertTrue(c.now_qpc() > 0)
                self.assertFalse(c.reconnect())
                self.assertEqual(list(c.frames(duration=0)), [])
                self.assertTrue(c.last_error)
                for bad in (-1001, 1001, False, float("nan"), float("inf")):
                    with self.assertRaises(ValueError):
                        c.sample(bad)
                with self.assertRaises(ValueError):
                    c.sample_at_qpc(0)
                with self.assertRaises(ValueError):
                    list(c.frames(0, duration=0.1))
                with self.assertRaises(TimeoutError):
                    c.wait_for_cursor(timeout=0.01)
                with self.assertRaises(ValueError):
                    c.wait_for_cursor(state="playing")
                path.write_bytes(b"AC01notaclock")
                self.assertFalse(c.reconnect())
            c.close()
            with self.assertRaises(RuntimeError):
                c.sample()

    def test_cursor_stability(self):
        with tempfile.TemporaryDirectory() as d, Clock(Path(d) / "unused") as c:
            first = Frame("cursor", 10, "paused")
            stable = Frame("cursor", 20, "paused")
            with (
                patch.object(c, "sample", side_effect=[first, stable, stable]) as sample,
                patch("audatown.clock.time.perf_counter", side_effect=[0, 0, 0, 0.01, 0.01, 0.03, 0.03]),
                patch("audatown.clock.time.sleep"),
            ):
                self.assertEqual(c.wait_for_cursor(state="paused", stable_ms=15), stable)
                self.assertEqual(sample.call_count, 3)

    def test_read_does_not_wait_for_local_lock(self):
        with tempfile.TemporaryDirectory() as d, Clock(Path(d) / "unused") as c, c._guard:
            self.assertEqual(c.sample().quality, "busy")

    def test_fallback(self):
        with tempfile.TemporaryDirectory() as d, patch("audatown.clock._native", side_effect=OSError):
            with Clock(Path(d) / "unused") as c:
                self.assertEqual(c.backend, "python")
            with self.assertRaises(RuntimeError):
                Clock(Path(d) / "unused", backend="rust")
