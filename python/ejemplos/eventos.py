# SPDX-License-Identifier: GPL-3.0-only
"""python -m ejemplos.eventos  ·  Observa cambios durante 30 segundos."""

from audatown import Audatown, AudatownError


def main():
    cliente = Audatown()
    desde = cliente.events()["next"]
    print("Observando cambios de transporte y proyecto durante 30 segundos.")
    for lote in cliente.watch(after=desde, duration=30, interval=0.25):
        if lote["gap"]:
            estado = cliente.session()
            print("Hay un hueco en el historial. Revisión actual", estado["revision"])
            continue
        for evento in lote["items"]:
            print(evento["id"], evento["type"], evento["state"], evento["revision"])


if __name__ == "__main__":
    try:
        main()
    except AudatownError as error:
        raise SystemExit(str(error)) from None
