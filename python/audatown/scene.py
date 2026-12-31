# SPDX-License-Identifier: GPL-3.0-only
"""Trayectorias XYZ de ejemplo. Formato JSON de AudioControl, sin dependencias 3D."""

from __future__ import annotations

import json
import math
import re
import time
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ._time import Seconds, to_ns
from ._timeline import Frame

XYZ = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class Trajectory:
    """Claves de un objeto en coordenadas normalizadas del visor."""

    label: str
    color: str
    times_ns: tuple[int, ...]
    points: tuple[XYZ, ...]

    def at_ns(self, ns: int) -> XYZ:
        """Busca el intervalo por tiempo absoluto local e interpola linealmente."""
        index = bisect_right(self.times_ns, ns)
        if index == 0:
            return self.points[0]
        if index == len(self.times_ns):
            return self.points[-1]
        left, right = self.times_ns[index - 1], self.times_ns[index]
        f = (ns - left) / (right - left)
        a, b = self.points[index - 1], self.points[index]
        return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f)


@dataclass(frozen=True, slots=True)
class Scene:
    """Escena de claves XYZ. El orden de los puntos coincide con objects."""

    title: str
    duration_ns: int
    objects: tuple[Trajectory, ...]

    @classmethod
    def load(cls, path: str | Path) -> Scene:
        """Abre un JSON como el de ejemplos/escena.json."""
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8-sig")))

    @classmethod
    def from_dict(cls, data: dict) -> Scene:
        """Valida las claves de cada trayectoria al cargar la escena."""
        if not isinstance(data, dict) or not isinstance(data.get("title", ""), str):
            raise ValueError("Se necesita una escena con título de texto.")
        duration = to_ns(data.get("durationSeconds"))
        rows = data.get("objects")
        if not duration or not isinstance(rows, list) or not rows:
            raise ValueError("La escena necesita duración positiva y objetos.")
        objects = []
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(f"El objeto {i} debe ser un diccionario.")
            label, color, keys = row.get("label"), row.get("color"), row.get("keys")
            if not isinstance(label, str) or not label.strip():
                raise ValueError(f"Falta la etiqueta del objeto {i}.")
            if not isinstance(color, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", color):
                raise ValueError(f"Color inválido en {label}. Usa #RRGGBB.")
            if not isinstance(keys, list) or len(keys) < 2:
                raise ValueError(f"El objeto {label} necesita al menos dos claves.")
            times: list[int] = []
            points: list[XYZ] = []
            for key in keys:
                if not isinstance(key, (list, tuple)) or len(key) != 4:
                    raise ValueError(f"Clave inválida en {label}. Usa [segundos, x, y, z].")
                t = to_ns(key[0])
                if times and t <= times[-1]:
                    raise ValueError(f"Las claves de {label} deben estar en orden temporal creciente.")
                if (
                    not all(type(v) in (float, int) and -1 <= v <= 1 and math.isfinite(v) for v in key[1:])
                    or key[3] < 0
                ):
                    raise ValueError(f"En {label}, X e Y van de -1 a 1 y Z de 0 a 1.")
                times.append(t)
                points.append((float(key[1]), float(key[2]), float(key[3])))
            if times[0] != 0 or times[-1] != duration:
                raise ValueError(f"Las claves de {label} deben cubrir desde 0 hasta durationSeconds.")
            objects.append(Trajectory(label, color, tuple(times), tuple(points)))
        return cls(data.get("title", ""), duration, tuple(objects))

    def at_ns(self, ns: int, *, repeat: bool = False) -> tuple[XYZ, ...]:
        """Coordenadas locales. Fuera de la duración fija los extremos o repite."""
        if type(ns) is not int:
            raise ValueError("El tiempo en ns debe ser un entero.")
        if repeat:
            ns %= self.duration_ns
        return tuple(obj.at_ns(ns) for obj in self.objects)

    def at(self, seconds: Seconds, *, repeat: bool = False) -> tuple[XYZ, ...]:
        """Coordenadas XYZ de todos los objetos en un instante, en segundos."""
        return self.at_ns(to_ns(seconds), repeat=repeat)


class Pose(NamedTuple):
    """Resultado para un fotograma. frame identifica la última lectura usada."""

    frame: Frame
    points: tuple[XYZ, ...]
    reset_trails: bool
    held: bool = False


class ScenePlayer:
    """Evalúa una escena ligada a la línea de tiempo de Audatown."""

    def __init__(self, scene: Scene, *, start: Seconds = 0, repeat: bool = False, hold_ms: float = 100):
        if type(repeat) is not bool:
            raise ValueError("repeat debe ser True o False.")
        if type(hold_ms) not in (int, float) or not 0 <= hold_ms <= 60000:
            raise ValueError("hold_ms debe estar entre 0 y 60000 ms.")
        self.scene = scene
        self.start_ns = to_ns(start)
        self.repeat = repeat
        self.hold_ns = round(hold_ms * 1_000_000)
        self._last: Pose | None = None
        self._last_valid = 0
        self._cycle = 0

    def reset(self) -> None:
        """Descarta el último fotograma y su historial visual."""
        self._last = None
        self._last_valid = 0
        self._cycle = 0

    def update(self, frame: Frame) -> Pose | None:
        """Calcula una pose para todos los objetos o None si se deben ocultar."""
        now = time.perf_counter_ns()
        last = self._last
        if frame.time_ns is None:
            if (
                frame.quality in ("gap", "busy")
                and last is not None
                and now - self._last_valid < self.hold_ns
            ):
                return Pose(last.frame, last.points, False, True)
            self.reset()
            return None
        ns = frame.time_ns - self.start_ns
        if ns < 0 or (not self.repeat and ns > self.scene.duration_ns):
            self.reset()
            return None
        cycle = ns // self.scene.duration_ns if self.repeat else 0
        cut = last is None or cycle != self._cycle or frame.discontinuous_from(last.frame)
        if last is not None and last.frame.time_ns == frame.time_ns and not cut:
            points = last.points
        else:
            points = self.scene.at_ns(ns, repeat=self.repeat)
        self._cycle = cycle
        self._last_valid = now
        self._last = Pose(frame, points, cut)
        return self._last
