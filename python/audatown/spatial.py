# SPDX-License-Identifier: GPL-3.0-only
"""A read-only common scene for independent viewers. No audio decoding and no project writes."""

from __future__ import annotations

import json
import math
import mmap
import re
import struct
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .scene import Scene

_POINT = struct.Struct("<Qfff")
_TIME = struct.Struct("<Q")
_LABEL = re.compile(r"[^\x00-\x1f]{1,80}")
_KEY = re.compile(r"[a-f0-9]{32}")
_COLOR = re.compile(r"#[a-fA-F0-9]{6}")


def _integer(value, low=0, high=2**63 - 1):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid scene integer.")
    return value


def _text(value):
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        raise ValueError("Invalid object ID or label.")
    return value


@dataclass(frozen=True, slots=True)
class ObjectTrack:
    id: str
    label: str
    color: str
    key: str
    start: int
    count: int
    active: tuple[tuple[int, int], ...]


class SpatialScene:
    """Load .acscene by memory mapping, or an ordinary AudioControl JSON scene."""

    def __init__(
        self, path: str | Path, *, bindings: dict[str, str] | None = None, preview_all: bool = False
    ):
        if type(preview_all) is not bool or bindings is not None and not isinstance(bindings, dict):
            raise ValueError("Invalid scene options.")
        self._data = self._json = None
        self.tracks: list[ObjectTrack] = []
        self.preview_all = preview_all
        self._mix: dict[str, dict[str, Any]] = {}
        self._solos = False
        self.policy = "guarded"
        file = Path(path)
        try:
            if file.suffix.lower() == ".acscene":
                with file.open("rb") as fp:
                    self._data = mmap.mmap(fp.fileno(), 0, access=mmap.ACCESS_READ)
                self._load_binary(bindings or {})
            elif file.suffix.lower() == ".json":
                if file.stat().st_size > 32 << 20:
                    raise ValueError("Use the compact scene format for large inputs.")
                self._load_json(file, bindings or {})
            else:
                raise ValueError("Choose .acscene or a JSON scene. Convert spatial metadata first.")
            if not 1 <= len(self.tracks) <= 256:
                raise ValueError("A scene must contain 1 to 256 objects.")
            _integer(self.duration, 1)
            if any(not isinstance(obj.key, str) for obj in self.tracks):
                raise ValueError("A binding must be a string.")
            ids = {track.id for track in self.tracks}
            if len(ids) != len(self.tracks) or (bindings and not set(bindings).issubset(ids)):
                raise ValueError("Duplicate or unknown scene ID.")
            keys = [track.key for track in self.tracks if track.key]
            if len(set(keys)) != len(keys) or any(not _KEY.fullmatch(k) for k in keys):
                raise ValueError("Choose a unique, current track key for each object.")
            self.linked = bool(keys)
            if not self.linked and not preview_all:
                raise ValueError("No track links. Provide --bind ID=key or explicitly use --preview-all.")
        except (KeyError, TypeError, RecursionError, AttributeError) as exc:
            self.close()
            raise ValueError("Invalid scene structure.") from exc
        except Exception:
            self.close()
            raise

    def close(self):
        self._json = None
        if self._data is not None:
            self._data.close()
            self._data = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _load_json(self, path, bindings):
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        self._json = Scene.from_dict(raw)
        self.rate = _integer(raw.get("rate", 48000), 1, 768000)
        self.duration = (self._json.duration_ns * self.rate + 500000000) // 1000000000
        self.policy = "linear"
        for index, row in enumerate(raw["objects"]):
            if type(row.get("id", index)) not in (int, str):
                raise ValueError("Expected an object ID as text or an integer.")
            uid = _text(str(row.get("id", index)))
            self.tracks.append(
                ObjectTrack(
                    uid,
                    _text(row["label"]),
                    row["color"],
                    bindings.get(uid, row.get("key", "")),
                    index,
                    0,
                    (),
                )
            )

    def _load_binary(self, bindings):
        data = self._data
        if len(data) < 12 or data[:8] != b"ACSCENE1":
            raise ValueError("Expected an AudioControl scene version 1.")
        size = _integer(struct.unpack_from("<I", data, 8)[0], 1, 1 << 20)
        if len(data) < 12 + size:
            raise ValueError("Truncated scene.")
        meta = json.loads(data[12 : 12 + size].decode("utf-8"))
        if (
            type(meta["version"]) is not int
            or meta["version"] != 1
            or not isinstance(meta["objects"], list)
            or not 1 <= len(meta["objects"]) <= 256
            or meta["coordinates"] != "ADM"
            or meta["interpolation"] not in ("hold", "guarded", "linear")
        ):
            raise ValueError("Unsupported scene conventions.")
        self.policy = meta["interpolation"]
        self.rate = _integer(meta["rate"], 1, 768000)
        self.duration = _integer(meta["duration"], 1)
        at = 12 + size
        for row in meta["objects"]:
            uid = _text(row["id"])
            count = _integer(row["count"], 1)
            end = at + count * _POINT.size
            if end > len(data) or not _COLOR.fullmatch(row["color"]):
                raise ValueError("Invalid object range or color.")
            key = bindings.get(uid, row.get("key", ""))
            if not isinstance(key, str):
                raise ValueError("Invalid binding.")
            intervals = []
            last = 0
            for start, stop in row.get("active", []):
                _integer(start, last, self.duration)
                last = _integer(stop, start + 1, self.duration)
                intervals.append((start, stop))
            # Validate in bounded chunks once, outside the real-time path.
            previous = -1
            for offset in range(at, end, _POINT.size * 16384):
                chunk = data[offset : min(end, offset + _POINT.size * 16384)]
                for t, x, y, z in _POINT.iter_unpack(chunk):
                    if not (
                        previous < t <= self.duration and -1 <= x <= 1 and -1 <= y <= 1 and -1 <= z <= 1
                    ):
                        raise ValueError("Check sample ordering, duration and normalized coordinates.")
                    previous = t
            self.tracks.append(
                ObjectTrack(uid, _text(row["label"]), row["color"], key, at, count, tuple(intervals))
            )
            at = end
        if at != len(data):
            raise ValueError("Unexpected trailing data.")

    def update_mix(self, rows: list[dict[str, Any]]) -> None:
        """Map by persistent key only. Ambiguous and missing associations are hidden."""
        known = {}
        duplicates = set()
        for row in rows:
            key = row.get("key")
            if not key:
                continue
            if key in known:
                duplicates.add(key)
            known[key] = row
        self._solos = any(row.get("solo") for row in rows)
        self._mix = {k: v for k, v in known.items() if k not in duplicates}

    @property
    def matched(self) -> int:
        return sum(bool(obj.key) and obj.key in self._mix for obj in self.tracks)

    def _position(self, obj, t, ns):
        if self._json is not None:
            return self._json.objects[obj.start].at_ns(ns)
        if obj.active:
            interval = bisect_right(obj.active, (t, self.duration + 1)) - 1
            if interval < 0 or t >= obj.active[interval][1]:
                return None
        stride = _POINT.size
        data = self._data
        count = bisect_right(
            range(obj.count), t, key=lambda i: _TIME.unpack_from(data, obj.start + i * stride)[0]
        )
        if not count:
            return None
        at = obj.start + (count - 1) * stride
        time_a, *a = _POINT.unpack_from(data, at)
        if time_a == t or count == obj.count or self.policy == "hold":
            return a
        time_b, *b = _POINT.unpack_from(data, at + stride)
        if self.policy == "guarded" and (2 * (time_b - time_a) > self.rate or math.dist(a, b) > 0.2):
            return a
        blend = (t - time_a) / (time_b - time_a)
        return [v + (w - v) * blend for v, w in zip(a, b, strict=True)]

    def frame(self, ns: int, *, repeat: bool = False) -> dict[str, Any]:
        """One absolute pose shared by all sinks. Metadata is never generated from PCM."""
        if type(ns) is not int:
            raise TypeError("Use nanoseconds.")
        if self._data is None and self._json is None:
            raise ValueError("The scene is closed.")
        t = (ns * self.rate + 500000000) // 1000000000
        if repeat and t >= 0:
            t %= self.duration
            ns = t * 1000000000 // self.rate
        objects = []
        if ns >= 0 and 0 <= t <= self.duration:
            for track in self.tracks:
                mixer = self._mix.get(track.key) if track.key else None
                if mixer is None:
                    if track.key or not self.preview_all or self._solos:
                        continue
                elif mixer["mute"] or (self._solos and not mixer["solo"]):
                    continue
                xyz = self._position(track, t, ns)
                if xyz is not None:
                    objects.append(
                        {
                            "id": track.id,
                            "label": track.label,
                            "color": track.color,
                            "xyz": xyz,
                            "peakDbfs": mixer.get("peak") if mixer else None,
                            "rmsDbfs": mixer.get("rms") if mixer else None,
                        }
                    )
        return {"rate": self.rate, "sample": str(max(0, t)), "objects": objects}
