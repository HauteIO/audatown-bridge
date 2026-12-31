# SPDX-License-Identifier: GPL-3.0-only
"""Reloj de solo lectura y funciones para bucles de renderizado."""

from __future__ import annotations

import ctypes as C
import math
import threading
import time
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from ._timeline import BUSY, OFFLINE, Frame, choose, decode


@lru_cache(maxsize=1)
def _native():
    # Una ruta absoluta evita buscar la DLL en el directorio de trabajo.
    dll = Path(__file__).resolve().with_name("_scan.dll")
    lib = C.CDLL(str(dll))
    scan = lib.audatown_scan_01
    u64 = C.c_uint64
    scan.argtypes = [C.c_char_p, C.c_size_t, C.c_uint32, C.c_uint32, u64, u64, u64, C.c_int64]
    scan.restype = C.c_int32
    return scan


def _selector(backend: str):
    if backend not in ("auto", "rust", "python"):
        raise ValueError("Elige backend='auto', 'rust' o 'python'.")
    if backend != "python":
        try:
            return _native(), "rust"
        except (OSError, AttributeError) as exc:
            if backend == "rust":
                raise RuntimeError("No se pudo cargar el acelerador de Windows x64.") from exc
    return choose, "python"


def _number(value: float, name: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not minimum <= value <= maximum:
        raise ValueError(f"{name} debe estar entre {minimum} y {maximum}.")
    return float(value)


class Clock:
    """Reloj local de solo lectura. Una conexión por visor, una consulta por imagen.

    La construcción intenta abrir el descriptor. Si Audatown está cerrado, sample()
    entrega offline. reconnect() permite abrirlo de nuevo fuera del renderizado.
    frames() ya gestiona la reconexión para los scripts de consola.
    """

    def __init__(self, path: str | Path | None = None, *, backend: str = "auto"):
        from . import _win

        self._win = _win
        self._selector, self.backend = _selector(backend)
        self._path = (
            Path(path).absolute() if path is not None else _win.DEFAULT.with_name("sesion.ac.clock")
        )
        self._guard = threading.Lock()
        self._reader = None
        self._closed = False
        self._contentions = 0
        self.last_error: str | None = None
        self.ticks_per_second = _win.FREQ
        self.reconnect()

    @classmethod
    def for_instance(cls, name: str, *, backend: str = "auto") -> Clock:
        """Abre únicamente el descriptor de reloj de la instancia elegida."""
        from .instances import instance_path

        path = instance_path(name)
        return cls(path.with_name(path.name + ".clock"), backend=backend)

    @property
    def contentions(self) -> int:
        """Cuántas veces el escritor tenía ocupado el mapa durante una consulta."""
        return self._contentions

    def now_qpc(self) -> int:
        """Contador de alto rendimiento de Windows, en ticks absolutos."""
        return self._win.ticks()

    def reconnect(self) -> bool:
        """Vuelve a leer el archivo .clock. Puede efectuar E/S de disco."""
        with self._guard:
            if self._closed:
                raise RuntimeError("Este reloj ya se cerró. Crea otro con Clock().")
            self._disconnect()
            try:
                self._reader = self._win.open_clock(self._path)
            except (OSError, ValueError):
                self.last_error = (
                    "Abre Audatown 4 con AudioControl y comprueba el acceso en Preferencias > General."
                )
                return False
            self.last_error = None
            return True

    def _disconnect(self) -> None:
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    def sample(self, lead_ms: float = 0.0) -> Frame:
        """Consulta el reloj con un ajuste visual opcional en milisegundos."""
        offset = 0
        if lead_ms != 0 or isinstance(lead_ms, bool):
            adjust = _number(lead_ms, "lead_ms", -1000, 1000)
            offset = round(adjust * self.ticks_per_second / 1000)
        return self._read(None, offset)

    def sample_at_qpc(self, ticks: int) -> Frame:
        """Consulta un instante absoluto de QueryPerformanceCounter."""
        if type(ticks) is not int or not 0 < ticks < (1 << 63):
            raise ValueError("El instante QPC debe ser un entero positivo de 64 bits con signo.")
        return self._read(ticks, 0)

    def wait_for_cursor(
        self, *, state: str | None = None, stable_ms: float = 80.0, timeout: float = 2.0
    ) -> Frame:
        """Espera un cursor estable tras pausar o detener. Uso en scripts.

        Algunas configuraciones siguen publicando ajustes breves después de
        confirmar la pausa. El bucle de renderizado debe seguir usando sample().
        """
        if state not in (None, "paused", "stopped"):
            raise ValueError("state debe ser 'paused', 'stopped' o None.")
        duration = _number(stable_ms, "stable_ms", 0, 60_000) / 1000
        end = time.perf_counter() + _number(timeout, "timeout", 0.001, 86400)
        last, since = None, 0.0
        while time.perf_counter() < end:
            frame = self.sample()
            now = time.perf_counter()
            if frame.quality == "cursor" and (state is None or state == frame.state):
                mark = (frame.segment, frame.state, frame.time_ns)
                if mark != last:
                    last, since = mark, now
                if now - since >= duration:
                    return frame
            else:
                last = None
            time.sleep(max(0.0, min(0.005, end - now)))
        raise TimeoutError("No se obtuvo un cursor estable dentro del plazo.")

    def _read(self, target: int | None, offset: int) -> Frame:
        if not self._guard.acquire(blocking=False):
            return BUSY
        try:
            if self._closed:
                raise RuntimeError("El reloj está cerrado.")
            reader = self._reader
            if reader is None:
                return OFFLINE
            try:
                contentions = reader.contentions
                buf = reader.snapshot()
                self._contentions += reader.contentions - contentions
                if buf is None:
                    return BUSY
                now = self._win.ticks()
                result = decode(
                    buf,
                    reader.sid,
                    self.ticks_per_second,
                    now,
                    now + offset if target is None else target,
                    self._selector,
                )
            except OSError:
                result = OFFLINE
            if result is OFFLINE:
                self._disconnect()
                self.last_error = "El reloj de Audatown dejó de publicar datos válidos."
            return result
        finally:
            self._guard.release()

    def frames(
        self, fps: float = 60.0, *, duration: float | None = None, lead_ms: float = 0.0, retry: float = 1.0
    ) -> Iterator[Frame]:
        """Iterador bloqueante para scripts. Omite las entregas que ya vencieron.

        fps es una cadencia solicitada. Para un visor con su propio bucle utiliza
        sample() una vez por fotograma y programa reconnect() en otro hilo.
        """
        step = 1 / _number(fps, "fps", 0.01, 10000)
        retry = _number(retry, "retry", 0.05, 3600)
        if duration is not None:
            duration = _number(duration, "duration", 0, 1_000_000_000)
        _number(lead_ms, "lead_ms", -1000, 1000)
        start = deadline = time.perf_counter()
        end = math.inf if duration is None else start + duration
        reopen = start + retry
        while not self._closed:
            now = time.perf_counter()
            if now >= end:
                return
            if now < deadline:
                time.sleep(min(deadline, end) - now)
                continue
            if self._reader is None and now >= reopen:
                self.reconnect()
                reopen = time.perf_counter() + retry
            if time.perf_counter() >= end:
                return
            frame = self.sample(lead_ms)
            if frame is OFFLINE and self._reader is None and reopen <= now:
                reopen = now + retry
            yield frame
            deadline += step
            now = time.perf_counter()
            if now > deadline:
                deadline += (math.floor((now - deadline) / step) + 1) * step

    def close(self) -> None:
        """Libera el mapa y el mutex. Es seguro llamar dos veces."""
        with self._guard:
            self._closed = True
            self._disconnect()

    def __enter__(self) -> Clock:
        if self._closed:
            raise RuntimeError("El reloj está cerrado.")
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self):
        if getattr(self, "_reader", None) is not None:
            self._reader.close()
