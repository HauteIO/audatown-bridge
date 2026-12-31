# SPDX-License-Identifier: GPL-3.0-only
"""Unidades del cliente. El protocolo transmite nanosegundos como texto."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

Seconds = int | float | str | Decimal
MAX_NS = 2**63 - 1


def to_ns(seconds: Seconds) -> int:
    """Segundos no negativos → nanosegundos redondeados al más cercano."""
    if isinstance(seconds, bool) or not isinstance(seconds, (str, Decimal, float, int)):
        raise ValueError("Indica los segundos con un número o texto decimal.")
    try:
        value = Decimal(str(seconds))
        if not value.is_finite() or value < 0 or value >= 10_000_000_000:
            raise ValueError
        if not value or value < Decimal("0.0000000005"):
            return 0
        with localcontext() as ctx:
            ctx.prec = max(32, len(value.as_tuple().digits) + 10)
            ns = int(value.scaleb(9).to_integral_value(rounding=ROUND_HALF_UP))
        if ns > MAX_NS:
            raise ValueError
        return ns
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError(
            "El tiempo debe ser finito, no negativo y caber en 64 bits. Usa punto decimal."
        ) from None


def from_ns(nanoseconds: int | str) -> float:
    """Nanosegundos del protocolo → segundos como float."""
    if not isinstance(nanoseconds, (int, str)) or isinstance(nanoseconds, bool):
        raise ValueError("Se necesita un número entero de nanosegundos.")
    n = int(nanoseconds)
    if not -(2**63) <= n <= MAX_NS:
        raise ValueError("Tiempo fuera del intervalo de 64 bits.")
    return n / 1_000_000_000
