# SPDX-License-Identifier: GPL-3.0-only
"""ADM-OSC output subset for Cartesian visualizers. No listener, gain or transport messages."""

from __future__ import annotations

import re
import struct
from collections.abc import Sequence

from ._osc import IMMEDIATE, element


class AdmOsc:
    """A fixed object assignment persists across mute/solo, gaps and changes in visibility."""

    def __init__(self, ids: Sequence[str], *, first: int | None = None):
        if not 1 <= len(ids) <= 256 or len(set(ids)) != len(ids):
            raise ValueError("Use 1 to 256 unique scene IDs.")
        if first is None:
            if not all(re.fullmatch(r"[1-9][0-9]{0,8}", uid) for uid in ids):
                raise ValueError(
                    "ADM-OSC requires positive numeric IDs. Use --adm-first 1 to number by scene order."
                )
            self.mapping = {uid: int(uid) for uid in ids}
        elif type(first) is int and 1 <= first <= 2**31 - len(ids):
            self.mapping = {uid: first + i for i, uid in enumerate(ids)}
        else:
            raise ValueError("--adm-first must be a positive object number.")
        self._mute = {
            uid: tuple(element(f"/adm/obj/{n}/mute", "i", struct.pack(">i", state)) for state in (0, 1))
            for uid, n in self.mapping.items()
        }

    def packet(self, scene: dict) -> bytes:
        active = {item["id"]: item["xyz"] for item in scene["objects"]}
        if len(active) != len(scene["objects"]) or not active.keys() <= self.mapping.keys():
            raise ValueError("Unknown or duplicate object.")
        result = bytearray(IMMEDIATE)
        for uid, n in self.mapping.items():
            if uid in active:
                xyz = active[uid]
                if len(xyz) != 3 or not all(-1 <= v <= 1 for v in xyz):
                    raise ValueError("Expected normalized ADM coordinates.")
                result += element(f"/adm/obj/{n}/xyz", "fff", struct.pack(">fff", *xyz))
            result += self._mute[uid][int(uid not in active)]
        return bytes(result)

    def clear(self) -> bytes:
        return self.packet({"objects": []})
