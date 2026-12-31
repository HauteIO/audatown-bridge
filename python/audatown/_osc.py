# SPDX-License-Identifier: GPL-3.0-only
"""Writers for immediate OSC 1.0 bundles. No network listener."""

from __future__ import annotations

import struct
from functools import lru_cache

IMMEDIATE = b"#bundle\0" + struct.pack(">Q", 1)


def string(s: str) -> bytes:
    if "\0" in s:
        raise ValueError("Invalid OSC string.")
    value = s.encode("utf-8") + b"\0"
    return value + b"\0" * (-len(value) % 4)


@lru_cache(maxsize=2048)
def _prefix(address: str, types: str) -> bytes:
    return string(address) + string("," + types)


def element(address: str, types: str, args: bytes) -> bytes:
    data = _prefix(address, types) + args
    return struct.pack(">I", len(data)) + data
