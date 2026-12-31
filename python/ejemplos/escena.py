# SPDX-License-Identifier: GPL-3.0-only
"""python -m ejemplos.escena  ·  Coordenadas para tu propio motor de dibujo."""

from pathlib import Path

from audatown import Clock, Scene, ScenePlayer


def main():
    escena = Scene.load(Path(__file__).with_name("escena.json"))
    visor = ScenePlayer(escena, repeat=True)
    with Clock() as reloj:
        # En tu propio motor, invoca visor.update(reloj.sample()) por imagen.
        # Aquí reducimos la salida a cinco líneas por segundo para poder leerla.
        for lectura in reloj.frames(5, duration=10):
            pose = visor.update(lectura)
            if pose is None:
                print("Sin pose disponible", lectura.quality)
                continue
            if pose.reset_trails:
                print("Reiniciar los rastros visuales")
            puntos = [
                f"{obj.label} ({x:+.2f}, {y:+.2f}, {z:+.2f})"
                for obj, (x, y, z) in zip(escena.objects, pose.points, strict=True)
            ]
            print(f"{pose.frame.seconds:9.3f} s", *puntos, "retenida" if pose.held else "")


if __name__ == "__main__":
    main()
