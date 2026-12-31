# SPDX-License-Identifier: GPL-3.0-only
"""Integer video timebases and viewer calibration. No audio or rendering dependency."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import median

from ._timeline import Frame

RATES = {
    "23.976": (24000, 1001, False),
    "24": (24, 1, False),
    "25": (25, 1, False),
    "29.97": (30000, 1001, False),
    "29.97df": (30000, 1001, True),
    "30": (30, 1, False),
    "48": (48, 1, False),
    "50": (50, 1, False),
    "59.94": (60000, 1001, False),
    "59.94df": (60000, 1001, True),
    "60": (60, 1, False),
}
_NS = 1_000_000_000


def _index(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("Expected a nonnegative integer frame or time.")
    return value


@dataclass(frozen=True, slots=True)
class FrameRate:
    """A rational rate. Drop-frame skips labels, never actual frames."""

    numerator: int
    denominator: int = 1
    drop_frame: bool = False

    def __post_init__(self):
        if (
            type(self.numerator) is not int
            or type(self.denominator) is not int
            or type(self.drop_frame) is not bool
            or (self.numerator, self.denominator, self.drop_frame) not in RATES.values()
        ):
            raise ValueError("Unsupported frame rate or drop-frame mode.")

    @classmethod
    def parse(cls, value: str) -> FrameRate:
        if not isinstance(value, str):
            raise TypeError("Use a named video rate or a rational string.")
        name = value.lower().replace(" ", "").replace("ndf", "")
        for label, (n, d, drop) in RATES.items():
            if name in (label, f"{n}/{d}" + ("df" if drop else "")):
                return cls(n, d, drop)
        raise ValueError("Unknown rate. Choose " + ", ".join(RATES))

    @property
    def nominal(self) -> int:
        return (self.numerator + self.denominator // 2) // self.denominator

    @property
    def skipped(self) -> int:
        return self.nominal // 15 if self.drop_frame else 0

    @property
    def frames_per_day(self) -> int:
        return (self.nominal * 600 - 9 * self.skipped) * 144

    def frame_at_ns(self, ns: int) -> int:
        """The frame containing this instant, including the first nanosecond of that frame."""
        return _index(ns) * self.numerator // (_NS * self.denominator)

    def ns_at_frame(self, frame: int) -> int:
        """First whole nanosecond belonging to the requested frame."""
        return (_index(frame) * self.denominator * _NS + self.numerator - 1) // self.numerator

    def format(self, frame: int) -> str:
        fps, drop = self.nominal, self.skipped
        frame = _index(frame) % self.frames_per_day
        if drop:
            first, short = fps * 60, fps * 60 - drop
            groups, rest = divmod(frame, first + 9 * short)
            extra = 0 if rest < first else 1 + (rest - first) // short
            frame += drop * (groups * 9 + extra)
        seconds, ff = divmod(frame, fps)
        minutes, ss = divmod(seconds, 60)
        hh, mm = divmod(minutes, 60)
        sep = ";" if drop else ":"
        return f"{hh:02}:{mm:02}:{ss:02}{sep}{ff:02}"

    def parse_timecode(self, text: str) -> int:
        """Timecode within one day, rejecting missing labels and the wrong delimiter."""
        if not isinstance(text, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}:[0-9]{2}[:;][0-9]{2}", text):
            raise ValueError("Invalid timecode.")
        hh, mm, ss, ff = (int(text[i : i + 2]) for i in (0, 3, 6, 9))
        if (
            hh >= 24
            or mm >= 60
            or ss >= 60
            or ff >= self.nominal
            or (text[8] == ";") != self.drop_frame
            or (mm % 10 and ss == 0 and ff < self.skipped)
        ):
            raise ValueError("Out-of-range or skipped timecode label.")
        minutes = hh * 60 + mm
        return (minutes * 60 + ss) * self.nominal + ff - self.skipped * (minutes - minutes // 10)


def calibrate(measurements_ms: Iterable[float]) -> dict[str, float]:
    """Estimate visual lead from measured visual-minus-audio delays, rejecting invalid values."""
    values = list(measurements_ms)
    if len(values) < 3 or any(type(v) not in (int, float) or not -1000 <= v <= 1000 for v in values):
        raise ValueError("Provide at least three measured offsets in [-1000, 1000] ms.")
    center = float(median(values))
    return {"leadMs": center, "madMs": float(median(abs(v - center) for v in values))}


@dataclass(frozen=True, slots=True)
class SyncProfile:
    """lead_ms predicts display time. offset_ns aligns the media origin at every transport state."""

    rate: FrameRate = FrameRate(24)
    lead_ms: float = 0.0
    offset_ns: int = 0
    start_frame: int = 0

    def __post_init__(self):
        if (
            not isinstance(self.rate, FrameRate)
            or type(self.offset_ns) is not int
            or abs(self.offset_ns) > 2**63 - 1
        ):
            raise ValueError("Check the frame rate and signed media offset in nanoseconds.")
        if (
            type(self.lead_ms) not in (float, int)
            or not -1000 <= self.lead_ms <= 1000
            or not math.isfinite(self.lead_ms)
        ):
            raise ValueError("Invalid display lead.")
        _index(self.start_frame)

    def project(self, frame: Frame) -> tuple[int, str] | None:
        """Return frame index and timecode. Missing positions and pre-roll stay unlocated."""
        if frame.time_ns is None or frame.time_ns + self.offset_ns < 0:
            return None
        index = self.rate.frame_at_ns(frame.time_ns + self.offset_ns)
        return index, self.rate.format(index + self.start_frame)
