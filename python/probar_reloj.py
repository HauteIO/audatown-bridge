# SPDX-License-Identifier: GPL-3.0-only
"""Haz doble clic para ver 30 segundos del reloj. Solo lectura, sin instalación."""

from audatown.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main(["clock", "--seconds", "30"]))
