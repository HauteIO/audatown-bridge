# SPDX-License-Identifier: GPL-3.0-only
"""Errores del cliente local."""

from __future__ import annotations


class AudatownError(Exception):
    """Fallo remoto, rechazo local o resultado pendiente de comprobación.

    Con operation_id se puede consultar el resultado mediante operation() o
    wait(). Un corte de comunicación puede dejar una acción sin confirmar.
    """

    def __init__(
        self, code: str, message: str, *, operation_id: str | None = None, retryable: bool = False
    ):
        self.code = code
        self.message = message
        self.operation_id = operation_id
        self.retryable = retryable
        where = f" · operación {operation_id}" if operation_id else ""
        super().__init__(f"{code}{where} · {message}")
