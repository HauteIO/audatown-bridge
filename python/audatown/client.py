# SPDX-License-Identifier: GPL-3.0-only
"""Operaciones de alto nivel de AudioControl. No usar en el renderizado."""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._time import Seconds, to_ns
from .controls import TrackControls
from .errors import AudatownError

if TYPE_CHECKING:
    from .audio import AudioSession

Reply = dict[str, Any]


def _seconds(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 86400:
        raise ValueError("El plazo debe ser positivo y de hasta un día.")
    return float(value)


def _identifier(value: str | int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("Se necesita un identificador entero.")
    text = str(value)
    if not text.isascii() or not text.isdecimal() or len(text) > 20 or str(int(text)) != text:
        raise ValueError("Identificador decimal inválido.")
    return text


class Audatown:
    """Cliente síncrono asociado a una sesión y un proyecto de Audatown.

    Una conexión por orden. Solo toma la sesión del archivo al construir el
    cliente. Después de reiniciar el editor crea un nuevo cliente. El identificador
    del proyecto se fija en la primera lectura con proyecto. No se repiten cambios.
    """

    def __init__(self, path: str | Path | None = None, *, timeout: float = 6.0):
        from . import _win

        self.timeout = _seconds(timeout)
        self._wire = _win.request
        try:
            self._connection = _win.load_session(_win.DEFAULT if path is None else Path(path))
        except OSError as exc:
            raise AudatownError("DISCONNECTED", str(exc)) from None
        self._sid = self._connection.get("sessionId")
        self._project = None

    @classmethod
    def for_instance(cls, name: str, *, timeout: float = 6.0) -> Audatown:
        """Conecta con una instancia explícita sin cambiar la sesión predeterminada."""
        from .instances import instance_path

        return cls(instance_path(name), timeout=timeout)

    def _send(
        self, method: str, params: Reply, *, change: bool = False, timeout: float | None = None
    ) -> Reply:
        try:
            result = self._wire(
                self._connection, method, params, self.timeout if timeout is None else timeout
            )
            if not isinstance(result, dict):
                raise ValueError
            if result.get("ok") is False and isinstance(result.get("error"), dict):
                err = result["error"]
                raise AudatownError(
                    err.get("code", "UNKNOWN"),
                    err.get("message", "Orden rechazada."),
                    operation_id=err.get("operationId"),
                    retryable=bool(err.get("retryable", False)),
                )
            if result.get("ok") is not True or not isinstance(result.get("data"), dict):
                raise ValueError
            return result["data"]
        except (OSError, ValueError, TypeError) as exc:
            if change:
                raise AudatownError(
                    "RESULT_UNKNOWN",
                    "Comunicación interrumpida. Comprueba el estado antes de repetir la acción.",
                ) from None
            if isinstance(exc, TimeoutError):
                raise AudatownError("TIMEOUT", "La consulta agotó el plazo de respuesta.") from None
            if isinstance(exc, OSError):
                raise AudatownError(
                    "DISCONNECTED", "La sesión ya no está disponible. Conecta un nuevo cliente."
                ) from None
            raise AudatownError("PROTOCOL", "Respuesta no válida de AudioControl.") from None

    def session(self) -> Reply:
        """Sesión, proyecto, revisión, permisos efectivos, duración y transporte."""
        info = self._send("session.get", {})
        sid, pid = info["sessionId"], info.get("projectId")
        if self._sid is not None and self._sid != sid:
            raise AudatownError("STALE_SESSION", "La sesión ha cambiado. Crea otro cliente.")
        if self._project is not None and self._project != pid:
            raise AudatownError("STALE_PROJECT", "Ha cambiado el proyecto. Crea otro cliente.")
        self._sid, self._project = sid, pid
        return info

    @staticmethod
    def _context(info: Reply) -> Reply:
        if not info.get("projectId"):
            raise AudatownError("NO_PROJECT", "Abre un proyecto en la primera ventana de Audatown.")
        return {"sessionId": info["sessionId"], "projectId": info["projectId"]}

    def _read(self, method: str, **params: Any) -> Reply:
        return self._send(method, {**self._context(self.session()), **params})

    def bridge_info(self) -> Reply:
        """Versión, tasa del proyecto, intervalos, pérdidas y catálogo."""
        return self._send("bridge.info", {"sessionId": self.session()["sessionId"]})

    def capabilities(self) -> Reply:
        """Servicios anunciados y permisos efectivos. Con un editor antiguo, solo la ABI."""
        sid = self.session()["sessionId"]
        try:
            return self._send("bridge.capabilities", {"sessionId": sid})
        except AudatownError as exc:
            if exc.code != "UNSUPPORTED":
                raise
            legacy = self._send("bridge.info", {"sessionId": sid})
            return {
                "version": 0,
                "abi": legacy["abi"],
                "sessionId": sid,
                "projectId": legacy.get("projectId"),
                "services": {},
                "methods": [],
                "allowed": [],
            }

    def audio(self) -> AudioSession:
        """Acceso PCM opcional. Requiere el extra audio y el permiso Edición y PCM."""
        from .audio import AudioSession

        return AudioSession(self)

    def timeline_events(self, after: str | int | None = None, *, limit: int = 100) -> Reply:
        """Cambios de pistas, clips y reemplazos. Si reset es cierto, relee snapshot()."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("El límite debe estar entre 1 y 100.")
        args = {} if after is None else {"after": _identifier(after)}
        return self._read("timeline.events", limit=limit, **args)

    def controls(self) -> TrackControls:
        """Conecta a los servicios opcionales de pistas, vista, CAF y edición por lotes."""
        return TrackControls(self)

    def transport(self) -> Reply:
        """Estado y selección. Para leer en cada fotograma usa Clock."""
        return self._read("transport.get")

    def loop(self) -> Reply:
        """Región de bucle y estado actual."""
        return self._read("loop.get")

    def _list(self, method: str, page_size: int, **params: Any) -> list[Reply]:
        if type(page_size) is not int or not 1 <= page_size <= 100:
            raise ValueError("page_size debe ser un entero de 1 a 100.")
        info = self.session()
        query = {**self._context(info), "limit": page_size, **params}
        rows: list[Reply] = []
        seen: set[str] = set()
        while True:
            page = self._send(method, query.copy())
            if page["revision"] != info["revision"]:
                raise AudatownError(
                    "STALE_CURSOR", "Cambió la revisión. Vuelve a solicitar la lista completa."
                )
            rows.extend(page["items"])
            cursor = page["nextCursor"]
            if cursor is None:
                return rows
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                raise AudatownError("PROTOCOL", "El puente devolvió un cursor de página no válido.")
            seen.add(cursor)
            query["cursor"] = cursor

    def tracks(self, *, page_size: int = 100) -> list[Reply]:
        """Todas las pistas con su nombre, tipo e identificador."""
        return self._list("tracks.list", page_size)

    def clips(self, track_id: str, *, page_size: int = 100) -> list[Reply]:
        """Clips de una pista, con límites absolutos expresados en ns."""
        return self._list("clips.list", page_size, trackId=track_id)

    def effects(self, *, page_size: int = 100) -> list[Reply]:
        """Catálogo de efectos disponibles en Audatown."""
        return self._list("effects.list", page_size)

    def commands(self, *, page_size: int = 100) -> list[Reply]:
        """Descriptores informativos de órdenes registradas. Puede incluir rutas locales."""
        return self._list("commands.list", page_size)

    def describe_command(self, command: str) -> Reply:
        """Firma de una orden registrada."""
        return self._read("commands.describe", command=command)

    def command_state(self, command: str) -> Reply:
        """Estado actual de una orden registrada."""
        return self._read("commands.state", command=command)

    def events(self, after: str | int = 0) -> Reply:
        """Eventos posteriores a after. Continúa con next y revisa gap."""
        return self._read("events.list", after=_identifier(after))

    def watch(
        self, *, after: str | int = 0, interval: float = 0.25, duration: float | None = None
    ) -> Iterator[Reply]:
        """Lotes de eventos por consulta periódica. No sustituye al reloj."""
        interval = _seconds(interval)
        if interval < 0.02:
            raise ValueError("El intervalo entre consultas de eventos debe ser de al menos 20 ms.")
        end = float("inf") if duration is None else time.perf_counter() + _seconds(duration)
        while time.perf_counter() < end:
            batch = self.events(after)
            after = batch["next"]
            if batch["items"] or batch["gap"]:
                yield batch
            time.sleep(max(0.0, min(interval, end - time.perf_counter())))

    def operation(self, operation_id: str | int) -> Reply:
        """Último resultado de una operación aceptada, incluso si falló."""
        return self._read("operation.get", operationId=_identifier(operation_id))

    def _observe(self, context: Reply, op: Reply, timeout: float) -> Reply:
        end = time.perf_counter() + timeout
        oid = op["operationId"]
        while op["status"] in ("queued", "dispatched"):
            time.sleep(max(0.0, min(0.012, end - time.perf_counter())))
            remaining = end - time.perf_counter()
            if remaining < 0.001:
                raise AudatownError(
                    "PENDING",
                    "Sin confirmación final. Consulta la operación con wait() u operation().",
                    operation_id=oid,
                )
            try:
                op = self._send("operation.get", {**context, "operationId": oid}, timeout=remaining)
            except AudatownError as exc:
                if exc.code == "TIMEOUT":
                    raise AudatownError(
                        "PENDING", "Consulta el resultado de la operación.", operation_id=oid
                    ) from None
                raise AudatownError(
                    exc.code, exc.message, operation_id=oid, retryable=exc.retryable
                ) from None
            if op["operationId"] != oid:
                raise AudatownError(
                    "PROTOCOL", "El resultado no corresponde a esta operación.", operation_id=oid
                )
        if op["status"] == "failed":
            raise AudatownError(
                op.get("failureCode") or "FAILED", "La operación ha fallado.", operation_id=oid
            )
        if op["status"] != "observed":
            raise AudatownError("PROTOCOL", "Estado de operación desconocido.", operation_id=oid)
        return op

    def wait(self, operation_id: str | int, *, timeout: float | None = None) -> Reply:
        """Espera una operación ya aceptada sin volver a enviarla."""
        period = self.timeout if timeout is None else _seconds(timeout)
        context = self._context(self.session())
        op = self._send("operation.get", {**context, "operationId": _identifier(operation_id)})
        return self._observe(context, op, period)

    def _change(self, method: str, wait: bool, *, info: Reply | None = None, **args: Any) -> Reply:
        if type(wait) is not bool:
            raise ValueError("wait debe ser True o False.")
        info = self.session() if info is None else info
        context = self._context(info)
        grants = info["grants"]
        required = "transport"
        if method in ("track.select", "selection.set"):
            required = "selection"
        elif method == "clip.rename":
            required = "rename"
        if required not in grants:
            raise AudatownError("FORBIDDEN", f"La sesión no ha concedido el permiso {required}.")
        request = dict(context, expectedRevision=info["revision"], requestKey=secrets.token_hex(16), **args)
        if method.startswith(("transport.", "loop.")):
            request["expectedEpoch"] = info["transport"]["epoch"]
        op = self._send(method, request, change=True)
        if not wait:
            return op
        return self._observe(context, op, self.timeout)

    def seek(self, seconds: Seconds, *, play: bool = False, wait: bool = True) -> Reply:
        """Mueve el cursor en reposo. Con play=True inicia o reposiciona la reproducción."""
        if type(play) is not bool:
            raise ValueError("play debe ser True o False.")
        return self._change(
            "transport.seek", wait, targetNs=str(to_ns(seconds)), mode="play" if play else "cursor"
        )

    def play(self, seconds: Seconds | None = None, *, wait: bool = True) -> Reply:
        """Reproduce desde un segundo, desde el cursor o reanuda si hay pausa."""
        if seconds is not None:
            return self.seek(seconds, play=True, wait=wait)
        info = self.session()
        self._context(info)
        t = info["transport"]
        if t["state"] == "paused":
            return self._change("transport.resume", wait, info=info)
        if t["state"] != "stopped" or t.get("positionNs") is None:
            raise AudatownError("STATE_MISMATCH", "Para reposicionar la reproducción usa play(segundos).")
        return self._change("transport.seek", wait, info=info, targetNs=t["positionNs"], mode="play")

    def pause(self, *, wait: bool = True) -> Reply:
        """Pausa una reproducción activa."""
        return self._change("transport.pause", wait)

    def resume(self, *, wait: bool = True) -> Reply:
        """Reanuda desde pausa."""
        return self._change("transport.resume", wait)

    def stop(self, *, wait: bool = True) -> Reply:
        """Detiene el transporte."""
        return self._change("transport.stop", wait)

    def set_loop(self, start: Seconds, end: Seconds, *, wait: bool = True) -> Reply:
        """Configura un bucle en segundos con el transporte detenido."""
        a, b = to_ns(start), to_ns(end)
        if b - a < 1_000_000:
            raise ValueError("El bucle debe durar al menos 1 ms.")
        return self._change("loop.set", wait, startNs=str(a), endNs=str(b))

    def clear_loop(self, *, wait: bool = True) -> Reply:
        """Quita el bucle con el transporte detenido."""
        return self._change("loop.clear", wait)

    def select(self, start: Seconds, end: Seconds, *, wait: bool = True) -> Reply:
        """Selecciona un intervalo de tiempo en segundos."""
        a, b = to_ns(start), to_ns(end)
        if b < a:
            raise ValueError("El final de la selección es anterior al inicio.")
        return self._change("selection.set", wait, startNs=str(a), endNs=str(b))

    def select_track(self, track_id: str, *, wait: bool = True) -> Reply:
        """Selecciona una pista devuelta por tracks()."""
        return self._change("track.select", wait, trackId=track_id)

    def rename_clip(self, track_id: str, clip_id: str, title: str, *, wait: bool = False) -> Reply:
        """Solicita cambiar el título. Un cambio real requiere confirmación local.

        Por defecto devuelve la operación para que se pueda atender el diálogo.
        Al aceptarse se modifica el historial. No se guarda el proyecto.
        """
        if not isinstance(title, str) or not title.strip() or len(title) > 256:
            raise ValueError("Escribe un título de entre 1 y 256 caracteres.")
        return self._change("clip.rename", wait, trackId=track_id, clipId=clip_id, title=title)
