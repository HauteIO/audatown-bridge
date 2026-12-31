# SPDX-License-Identifier: GPL-3.0-only
"""Consulta el transporte. Solo reproduce si indicas --reproducir SEGUNDOS."""

import argparse

from audatown import Audatown, AudatownError, Clock


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reproducir", metavar="SEGUNDOS", help="Cambiar la reproducción desde este instante.")
    args = p.parse_args()
    cliente = Audatown()
    if args.reproducir is None:
        print(cliente.transport())
        return
    operacion = cliente.play(args.reproducir)
    print("Orden confirmada", operacion["operationId"])
    with Clock() as reloj:
        for f in reloj.frames(4, duration=3):
            print(f.state, f.seconds, f.quality)
    # El programa termina sin enviar una orden de parada. Puedes seguir
    # escuchando en el editor o detenerlo con python -m audatown stop.


if __name__ == "__main__":
    try:
        main()
    except AudatownError as error:
        raise SystemExit(str(error)) from None
