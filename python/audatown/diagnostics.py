# SPDX-License-Identifier: GPL-3.0-only
"""Bounded viewer statistics. These measurements do not measure speaker-to-display latency."""

from __future__ import annotations

import math
from collections import Counter, deque
from itertools import pairwise
from typing import Any

from ._timeline import Frame


def _stats(data: list[int]) -> dict[str, float] | None:
    if not data:
        return None
    samples = sorted(data)
    return {
        label: round(samples[math.ceil(q * len(samples)) - 1] / 1000, 3)
        for label, q in (("median", 0.5), ("p95", 0.95), ("p99", 0.99), ("max", 1))
    }


class ClockStats:
    """Supply consecutive monotonic nanoseconds and the clock reader cost for each frame."""

    def __init__(self, hz: float, window: int = 4096):
        if type(hz) not in (int, float) or not 1 <= hz <= 10000:
            raise ValueError("Invalid sample frequency.")
        if type(window) is not int or not 2 <= window <= 100000:
            raise ValueError("Invalid measurement window.")
        self.hz = hz
        self.period = round(1_000_000_000 / hz)
        self.window: deque[tuple[int, int, str, bool]] = deque(maxlen=window)
        self.previous: Frame | None = None

    def observe(self, sample: Frame, when_ns: int, read_ns: int):
        if (
            type(when_ns) is not int
            or type(read_ns) is not int
            or min(when_ns, read_ns) < 0
            or (self.window and when_ns < self.window[-1][0])
        ):
            raise ValueError("Use increasing monotonic nanoseconds.")
        cut = self.previous is not None and sample.discontinuous_from(self.previous)
        self.window.append((when_ns, read_ns, sample.quality, cut))
        if sample.time_ns is not None:
            self.previous = sample

    def report(self) -> dict[str, Any]:
        points = list(self.window)
        intervals = [b[0] - a[0] for a, b in pairwise(points)]
        elapsed = sum(intervals)
        return {
            "requestedHz": self.hz,
            "readings": len(points),
            "effectiveHz": round(1e9 * len(intervals) / elapsed, 3) if elapsed else None,
            "quality": dict(Counter(p[2] for p in points)),
            "discontinuities": sum(p[3] for p in points),
            "readUs": _stats([p[1] for p in points]),
            "jitterUs": _stats([abs(d - self.period) for d in intervals]),
            "lateIntervals": sum(t > 1.5 * self.period for t in intervals),
        }
