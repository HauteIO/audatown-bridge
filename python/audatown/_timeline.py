# SPDX-License-Identifier: GPL-3.0-only
"""AudioControl ABI 0.1. Intérprete independiente del sistema operativo."""

from __future__ import annotations

import math
import struct
from typing import NamedTuple

_HEADER = struct.Struct("<IHHIIIIIIQQqQ")
_SLOT = struct.Struct("<IIQQQQQqqQqqqqqddQII")
_SIZE_HEADER = (0x314D4341, 0, 1, 64, 144, 256)
SIZE = _HEADER.size + 256 * _SLOT.size
assert _HEADER.size == 64 and _SLOT.size == 144
_STATES = ("stopped", "playing", "paused", "recording", "unknown")


class Frame(NamedTuple):
    """Una lectura inmutable, común a todos los objetos del fotograma.

    Solo output_estimate y cursor tienen posición. Los identificadores son
    enteros del reloj. Las respuestas JSON de Audatown usan cadenas decimales.
    """

    quality: str
    time_ns: int | None = None
    state: str = "unknown"
    session_id: int = 0
    project_id: int = 0
    stream_id: int = 0
    epoch: int = 0
    sequence: int = 0
    flags: int = 0
    project_rate_hz: float = 0.0
    device_rate_hz: float = 0.0
    latency_ns: int | None = None
    loop_ns: tuple[int, int] | None = None

    @property
    def seconds(self) -> float | None:
        """Tiempo absoluto del proyecto. None nunca debe sustituirse por cero."""
        return None if self.time_ns is None else self.time_ns / 1_000_000_000

    @property
    def segment(self) -> tuple[int, int, int, int]:
        """Identidad de un tramo continuo de reproducción."""
        return self.session_id, self.project_id, self.stream_id, self.epoch

    def discontinuous_from(self, previous: Frame | None) -> bool:
        """Indica cuándo reiniciar los rastros o filtros visuales."""
        if self.time_ns is None:
            return False
        return (
            previous is None
            or previous.time_ns is None
            or self.segment != previous.segment
            or self.state != previous.state
            or self.time_ns < previous.time_ns
            or (self.sequence != previous.sequence and bool(self.flags & (8 | 16)))
            or (self.state != "playing" and self.time_ns != previous.time_ns)
        )

    def sample_index(self, rate_hz: int) -> int | None:
        """Índice de muestra del proyecto al redondear al entero más cercano."""
        if type(rate_hz) is not int or rate_hz <= 0:
            raise ValueError("La frecuencia debe ser un entero positivo.")
        return None if self.time_ns is None else _nearest(self.time_ns * rate_hz, 1_000_000_000)


OFFLINE = Frame("offline")
BUSY = Frame("busy")
GAP = Frame("gap")
EMPTY = Frame("no_project")
RECORDING = Frame("recording", state="recording")


def _nearest(value: int, divisor: int) -> int:
    """Redondeo simétrico a la unidad, también para tiempos negativos."""
    if value < 0:
        return -((-value + divisor // 2) // divisor)
    return (value + divisor // 2) // divisor


def choose(buf: bytes, length: int, n: int, nxt: int, sid: int, project: int, hz: int, target: int) -> int:
    """Devuelve el índice del registro, -1 si falta o -2 si el mapa es inválido."""
    if length != SIZE or n > 256 or nxt >= 256:
        return -2
    cursor = chosen = -1
    latest = 0
    unpack = _SLOT.unpack_from
    for age in range(n):
        index = (nxt - 1 - age) & 255
        r = unpack(buf, 64 + 144 * index)
        start, flags, state = r[7], r[1], r[18]
        if (
            r[0] != 144
            or r[2] != sid
            or r[3] != project
            or r[9] != hz
            or not r[5]
            or start <= 0
            or state > 4
            or not math.isfinite(r[15])
        ):
            return -2
        if not flags & 1:
            break
        if not flags & 2:
            if cursor == -1:
                cursor = index
            if state != 1 and start <= target:
                break
        elif (
            state == 1
            and r[19] > 0
            and math.isfinite(r[16])
            and r[16] > 0
            and latest < start <= target < r[8]
        ):
            # Los registros se recorren del más reciente al más antiguo.
            # Un salto puede superponer dos generaciones en el mapa.
            chosen, latest = index, start
    return chosen if chosen >= 0 else cursor


def decode(buf: bytes, sid: int, hz: int, now: int, target: int, selector=choose) -> Frame:
    """Solo interpola en [inicio, fin) de un único intervalo publicado."""
    if len(buf) != SIZE:
        return OFFLINE
    h = _HEADER.unpack_from(buf)
    n, nxt, live, session, project, beat, rate = h[6:]
    if (
        h[:6] != _SIZE_HEADER
        or n > 256
        or nxt >= 256
        or not live & 1
        or session != sid
        or not sid
        or hz <= 0
        or rate != hz
        or beat <= 0
        or not 0 <= now - beat <= hz // 4
    ):
        return OFFLINE
    if not project or not n:
        return EMPTY
    if target <= 0:
        return GAP
    index = selector(buf, SIZE, n, nxt, sid, project, hz, target)
    if index == -1:
        return GAP
    if not 0 <= index < 256:
        return OFFLINE
    r = _SLOT.unpack_from(buf, 64 + 144 * index)
    output = bool(r[1] & 2)
    if output:
        latest = r[7]
        span = r[8] - latest
        elapsed = target - latest
        ns = _nearest((span - elapsed) * r[10] + elapsed * r[11], span)
    else:
        if not 0 <= now - r[7] <= hz // 4:
            return GAP
        if r[18] == 3:
            return RECORDING
        if r[18] not in (0, 2):
            return GAP
        ns = r[10]
    return Frame(
        "output_estimate" if output else "cursor",
        ns,
        _STATES[r[18]],
        sid,
        project,
        r[4],
        r[6],
        r[5],
        r[1],
        r[15],
        r[16] if output else 0.0,
        r[14] if output else None,
        (r[12], r[13]) if r[1] & 4 and r[12] < r[13] else None,
    )
