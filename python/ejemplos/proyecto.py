# SPDX-License-Identifier: GPL-3.0-only
"""python -m ejemplos.proyecto  ·  Consulta pistas y clips de la primera ventana."""

from audatown import Audatown, AudatownError, from_ns


def main():
    proyecto = Audatown()
    datos = proyecto.session()
    print("Permisos concedidos", ", ".join(datos["grants"]))
    if not datos["projectId"]:
        print("Abre un proyecto en Audatown.")
        return
    print("Duración", from_ns(datos["durationNs"]), "s")
    for pista in proyecto.tracks():
        print(f"{pista['trackId']}   {pista['name']}")
        for clip in proyecto.clips(pista["trackId"]):
            ini, fin = from_ns(clip["startNs"]), from_ns(clip["endNs"])
            print(f"   {ini:9.3f} a {fin:9.3f} s   {clip['title']}")


if __name__ == "__main__":
    try:
        main()
    except AudatownError as error:
        raise SystemExit(str(error)) from None
