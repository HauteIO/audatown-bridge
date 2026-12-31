# SPDX-License-Identifier: GPL-3.0-only
"""Output-only OSC for Omniphony Studio 0.8. No renderer controls, audio or credentials."""

from __future__ import annotations

import math
import struct

from ._osc import IMMEDIATE as _IMMEDIATE
from ._osc import element
from ._osc import string as _string


def _message(address: str, types: str, args: bytes) -> bytes:
    return element("/omniphony/" + address, types, args)


def _dbfs(value):
    return min(60.0, max(-160.0, float(value))) if value is not None and math.isfinite(value) else -100.0


class Omniphony:
    """Emit complete, self-healing object frames for the unmodified passive OSC listener."""

    def __init__(self):
        self._generation = 0
        self._objects = ()
        self._last = -1
        self._rate = 48000

    def packets(self, scene: dict, *, reset: bool = False) -> list[bytes]:
        rows = scene["objects"]
        rate, sample = scene["rate"], int(scene["sample"])
        ids = tuple(obj["id"] for obj in rows)
        if not (0 <= sample < 2**63 and 1 <= rate <= 768000 and len(ids) <= 256):
            raise ValueError("Invalid spatial frame.")
        if reset or self._last < 0 or sample < self._last or ids != self._objects or rate != self._rate:
            self._generation += 1
        generation = self._generation
        self._objects, self._last, self._rate = ids, sample, rate
        header = _message("spatial/frame", "hhii", struct.pack(">qqii", sample, generation, len(rows), 0))
        header += _message("timestamp", "hd", struct.pack(">qd", sample, sample / rate))
        packets = []
        bundle = bytearray(_IMMEDIATE + header)
        # Studio removes IDs >= count. Use dense slots and keep the original ID in the label.
        for index, obj in enumerate(rows):
            pos = obj["xyz"]
            if len(pos) != 3 or not all(-1 <= v <= 1 for v in pos):
                raise ValueError("Use finite ADM Cartesian coordinates in [-1, 1].")
            name = _string(obj["label"])
            # Studio 0.8's actual XYZ decoder uses a direct-speaker index before gain.
            # -1 means an object. Do not invent a speaker assignment or a renderer level.
            meta = (
                struct.pack(">i", 0)
                + _string("")
                + struct.pack(">q", generation)
                + _string("")
                + struct.pack(">i", 0)
            )
            payload = struct.pack(">fffiiiiq", *pos, -1, 0, 0, 0, generation) + name
            group = _message(f"object/{index}/meta", "ishsi", meta)
            group += _message(f"object/{index}/xyz", "fffiiiihs", payload)
            if obj.get("peakDbfs") is not None:
                levels = struct.pack(">ff", _dbfs(obj["peakDbfs"]), _dbfs(obj.get("rmsDbfs")))
                group += _message(f"meter/object/{index}", "ff", levels)
            if len(group) > 1024:
                raise ValueError("Object label too long for OSC.")
            if len(bundle) + len(group) > 60_000:
                packets.append(bytes(bundle))
                bundle = bytearray(_IMMEDIATE + header)
            bundle += group
        packets.append(bytes(bundle))
        return packets

    def clear(self) -> bytes:
        return self.packets({"rate": self._rate, "sample": "0", "objects": []}, reset=True)[0]
