# SPDX-License-Identifier: GPL-3.0-only
"""Local, duration-preserving DSP. All intervals are half-open sample frames."""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from typing import Any

import numpy as np


def _number(value: float, lower: float, upper: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lower <= value <= upper:
        raise ValueError(f"Expected a finite value between {lower} and {upper}.")
    return float(value)


def _frames(value: int, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise ValueError(f"Expected an integer frame count or position >= {minimum}.")
    return value


def db(value: float) -> float | None:
    """Amplitude to decibels. Silence is represented as JSON null."""
    return 20.0 * math.log10(value) if value > 0 else None


@dataclass(frozen=True, slots=True, eq=False)
class AudioBlock:
    """Dry float32 audio, [channel, frame]. A 1-D input is treated as mono."""

    rate: int
    data: np.ndarray

    def __post_init__(self):
        if type(self.rate) is not int or not 1 <= self.rate <= 768_000:
            raise ValueError("Invalid sample rate.")
        source = np.asarray(self.data)
        if source.dtype.kind not in "fiu":
            raise ValueError("Expected real samples, normalized to floating point full scale.")
        if source.ndim == 1:
            source = source[np.newaxis, :]
        if source.ndim != 2 or source.shape[0] not in (1, 2) or not source.shape[1]:
            raise ValueError("Use one or two channels with at least one frame.")
        data = np.array(source, dtype="<f4", order="C", copy=True)
        if not np.isfinite(data).all():
            raise ValueError("Samples must be finite.")
        data.flags.writeable = False
        object.__setattr__(self, "data", data)

    @property
    def channels(self) -> int:
        return self.data.shape[0]

    @property
    def frames(self) -> int:
        return self.data.shape[1]

    def _new(self, data: np.ndarray) -> AudioBlock:
        return AudioBlock(self.rate, data)

    def gain(self, db_gain: float) -> AudioBlock:
        return self._new(self.data * (10.0 ** (_number(db_gain, -120, 60) / 20)))

    def normalize(self, peak_dbfs: float = -1.0) -> AudioBlock:
        target = 10.0 ** (_number(peak_dbfs, -120, 0) / 20)
        peak = float(np.max(np.abs(self.data)))
        return self if not peak else self._new(self.data * (target / peak))

    def fade(self, *, fade_in: int = 0, fade_out: int = 0) -> AudioBlock:
        if _frames(fade_in) + _frames(fade_out) > self.frames:
            raise ValueError("The fades cannot overlap.")
        samples = self.data.copy()
        if fade_in:
            samples[:, :fade_in] *= np.linspace(0, 1, fade_in)
        if fade_out:
            samples[:, -fade_out:] *= np.linspace(0, 1, fade_out)[::-1]
        return self._new(samples)

    def shift(self, frames: int) -> AudioBlock:
        """Positive delays, negative advances. Vacated samples become silence."""
        if type(frames) is not int or abs(frames) >= self.frames:
            raise ValueError("The shift would remove the entire signal.")
        out = np.zeros_like(self.data)
        if frames >= 0:
            out[:, frames:] = self.data[:, : self.frames - frames]
        else:
            out[:, :frames] = self.data[:, -frames:]
        return self._new(out)

    def compressor(
        self,
        threshold_db: float = -18.0,
        ratio: float = 3.0,
        *,
        attack_ms: float = 8.0,
        release_ms: float = 120.0,
        makeup_db: float = 0.0,
    ) -> AudioBlock:
        """Linked peak compressor with a hard knee, smoothed attack and dB release."""
        from scipy.signal import lfilter

        threshold = _number(threshold_db, -96, 0)
        ratio = _number(ratio, 1, 100)
        attack = _number(attack_ms, 0.01, 2000) * self.rate / 1000
        release = _number(release_ms, 1, 10_000) * self.rate / 1000
        peak = np.maximum(1e-12, np.max(np.abs(self.data), axis=0))
        reduction = np.maximum(0, 20 * np.log10(peak) - threshold) * (1 - 1 / ratio)
        ramp = np.arange(self.frames, dtype=np.float64) * (20.0 / release)
        env = np.maximum.accumulate(reduction + ramp) - ramp
        alpha = math.exp(-1 / attack)
        smoothed = lfilter([1 - alpha], [1, -alpha], env)
        return self._new(self.data * np.power(10, (_number(makeup_db, -60, 36) - smoothed) / 20))

    def lufs(self) -> float | None:
        """Integrated gated loudness. Shorter than 400 ms and gated silence yield None."""
        if self.frames * 5 < self.rate * 2 or self.rate < 8000 or not self.data.any():
            return None
        import pyloudnorm as pyln

        with np.errstate(divide="ignore", invalid="ignore"), warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=RuntimeWarning, module=r"pyloudnorm\..*")
            loudness = pyln.Meter(self.rate, filter_class="DeMan").integrated_loudness(
                self.data.T.astype(np.float64)
            )
        return float(loudness) if math.isfinite(loudness) else None

    def analyze(self) -> dict[str, Any]:
        peaks = np.max(np.abs(self.data), axis=1)
        rms = np.sqrt(np.mean(np.square(self.data, dtype=np.float64), axis=1))
        return {
            "rate": self.rate,
            "frames": self.frames,
            "channels": self.channels,
            "peakDbfs": db(float(max(peaks))),
            "rmsDbfs": db(float(np.sqrt(np.mean(rms**2)))),
            "lufs": self.lufs(),
            "overFullScale": int(np.count_nonzero(np.abs(self.data) > 1)),
            "perChannel": [
                {"peakDbfs": db(float(p)), "rmsDbfs": db(float(r))} for p, r in zip(peaks, rms, strict=True)
            ],
        }

    def match_loudness(
        self, reference: AudioBlock, *, ceiling_dbfs: float = -1.0, max_gain_db: float = 18.0
    ) -> tuple[AudioBlock, dict[str, float | bool]]:
        """Match integrated LUFS subject to a sample-peak ceiling and gain limit."""
        target, original = reference.lufs(), self.lufs()
        if target is None or original is None:
            raise ValueError("Use audible regions of at least 400 ms for LUFS matching.")
        maximum = _number(max_gain_db, 0, 60)
        ceiling = _number(ceiling_dbfs, -36, 0)
        peak = db(float(np.max(np.abs(self.data))))
        if peak is None:
            raise ValueError("Cannot match a silent signal.")
        requested = target - original
        applied = min(max(-maximum, requested), maximum, ceiling - peak)
        return self.gain(applied), {
            "referenceLufs": target,
            "sourceLufs": original,
            "gainDb": applied,
            "limited": not math.isclose(requested, applied, abs_tol=1e-5),
            "ceilingDbfs": ceiling,
        }

    def silence_regions(self, *, threshold_dbfs: float = -55, min_ms: float = 200) -> list[tuple[int, int]]:
        """Peak gate in 10 ms windows. End positions are exclusive."""
        threshold = 10 ** (_number(threshold_dbfs, -150, 0) / 20)
        window = max(1, round(self.rate / 100))
        starts = np.arange(0, self.frames, window)
        flags = np.maximum.reduceat(np.max(np.abs(self.data), axis=0), starts) < threshold
        return _regions(flags, self.rate, window, self.frames, min_ms, 0)

    def detect_dialogue(
        self, *, mode: int = 2, min_ms: float = 100, join_ms: float = 160
    ) -> list[tuple[int, int]]:
        """WebRTC voice activity candidates, not a speaker or language classifier."""
        import webrtcvad
        from scipy.signal import resample_poly

        if type(mode) is not int or not 0 <= mode <= 3:
            raise ValueError("WebRTC aggressiveness must be between 0 and 3.")
        if not 8000 <= self.rate <= 384000:
            raise ValueError("VAD requires a rate from 8 to 384 kHz.")
        gcd = math.gcd(self.rate, 16000)
        resampled = resample_poly(self.data, 16000 // gcd, self.rate // gcd, axis=1)
        pcm = np.rint(np.clip(resampled, -1.0, 1.0) * 32767).astype("<i2")
        pcm = np.pad(pcm, ((0, 0), (0, -pcm.shape[1] % 320)))
        flags = np.zeros(pcm.shape[1] // 320, dtype=bool)
        for channel in pcm:
            vad = webrtcvad.Vad(mode)
            for i, block in enumerate(channel.reshape(-1, 320)):
                flags[i] |= vad.is_speech(block.tobytes(), 16000)
        return _regions(flags, self.rate, self.rate / 50, self.frames, min_ms, join_ms)

    def compare(self, candidate: AudioBlock, *, max_lag: int, envelope: bool = False) -> dict[str, Any]:
        """Positive lag means the candidate follows the reference. Never changes the project."""
        from scipy.signal import correlate

        if self.rate != candidate.rate or self.frames != candidate.frames:
            raise ValueError("Comparison requires equal frame counts and sample rates.")
        if _frames(max_lag) > self.frames // 2 or self.frames < 16:
            raise ValueError("Use at least 16 frames and a lag up to half the interval.")
        if not isinstance(envelope, bool):
            raise TypeError("envelope must be a bool")
        step = max(1, round(self.rate / 200)) if envelope else 1
        length = self.frames // step
        if length < 16:
            raise ValueError("Use at least 16 envelope windows.")

        def series(block: AudioBlock):
            if envelope:
                windows = block.data[:, : length * step].reshape(block.channels, length, step)
                return np.sqrt(np.mean(np.square(windows, dtype=np.float64), axis=(0, 2)))
            # Avoid phase cancellation for stereo by selecting corresponding channels below.
            return block.data[min(best, block.channels - 1)].astype(np.float64)

        best = int(np.argmax(np.var(self.data, axis=1))) if self.channels == candidate.channels else 0
        x, y = series(self), series(candidate)
        lags = np.arange(-(max_lag // step), max_lag // step + 1)
        left_x, left_y = np.maximum(-lags, 0), np.maximum(lags, 0)
        n = length - np.abs(lags)

        def sums(z, left):
            integral = np.concatenate(([0.0], np.cumsum(z, dtype=np.float64)))
            return integral[left + n] - integral[left]

        sx, sy = sums(x, left_x), sums(y, left_y)
        xx = sums(x * x, left_x) - sx * sx / n
        yy = sums(y * y, left_y) - sy * sy / n
        scale = np.sqrt(np.maximum(0, xx) * np.maximum(0, yy))
        numerator = correlate(y, x, mode="full", method="fft")[length - 1 + lags] - sx * sy / n
        scores = np.divide(numerator, scale, out=np.zeros_like(scale), where=scale > 1e-12 * n)
        scores = np.clip(scores, -1, 1)
        index = int(np.argmax(scores))
        peak = float(scores[index])
        lag = int(lags[index]) * step if peak > 0 else 0
        # Reject repetitive or weak matches instead of automatically shifting a translation.
        distant = scores[np.abs(lags - lags[index]) * step > max(step, self.rate // 100)]
        alternative = max(0.0, float(distant.max())) if distant.size else 0.0
        return {
            "lagFrames": lag,
            "shiftFrames": -lag,
            "correlation": peak,
            "resolutionFrames": step,
            "alternative": alternative,
            "reliable": peak >= 0.65 and peak - alternative >= 0.08 and abs(lag) < max_lag,
        }

    def align(self, candidate: AudioBlock, *, max_lag: int, envelope: bool = False) -> AudioBlock:
        result = self.compare(candidate, max_lag=max_lag, envelope=envelope)
        if not result["reliable"]:
            raise ValueError("Ambiguous alignment. Choose the dialogue boundaries manually.")
        return candidate.shift(result["shiftFrames"])


def _regions(
    flags: np.ndarray, rate: int, window: float, frames: int, minimum_ms: float, join_ms: float
) -> list[tuple[int, int]]:
    minimum = max(1, round(_number(minimum_ms, 0, 3_600_000) * rate / 1000))
    join = round(_number(join_ms, 0, 60_000) * rate / 1000)
    edges = np.flatnonzero(np.diff(np.r_[False, flags, False])).reshape(-1, 2)
    result: list[tuple[int, int]] = []
    for left, right in edges:
        start, end = round(int(left) * window), min(frames, round(int(right) * window))
        if right == len(flags):
            end = frames
        if result and start - result[-1][1] <= join:
            start = result.pop()[0]
        if start < end:
            result.append((start, end))
    return [(start, end) for start, end in result if end - start >= minimum]
