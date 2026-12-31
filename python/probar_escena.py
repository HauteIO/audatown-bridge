# SPDX-License-Identifier: GPL-3.0-only
"""Ejemplo de visor de solo lectura con Tkinter. Ejecuta python probar_escena.py."""

from __future__ import annotations

import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from audatown import Clock, Frame, Scene, ScenePlayer

BG = "#10151d"
SUBTLE = "#9cabbf"
TEXT = "#eef3fc"
GRID = "#283745"
MINT = "#57e4c3"


def project(x, y, z):
    """Proyección axonométrica fija. Z representa la altura."""
    return 297 + 145 * x - 104 * y, 323 + 62 * x + 80 * y - 142 * z


class Viewer:
    def __init__(self, root: tk.Tk, clock: Clock):
        self.root, self.clock = root, clock
        self.scene = Scene.load(Path(__file__).with_name("ejemplos") / "escena.json")
        self.player = ScenePlayer(self.scene, repeat=True)
        self.preview = None
        self.reopen = time.perf_counter() + 1
        self.pending = None
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.timer = None
        root.title("Audatown 4  ·  Reloj y objetos XYZ")
        root.resizable(False, False)
        self.canvas = c = tk.Canvas(root, width=880, height=548, bg=BG, highlightthickness=0)
        c.pack()
        self.text(30, 32, "AUDATOWN  /  PYTHON", SUBTLE, 13, bold=True)
        self.text(30, 65, "Escena de prueba", TEXT, 25, bold=True)
        self.text(854, 37, "SOLO LECTURA", MINT, 12, anchor="e", bold=True)
        c.create_line(30, 93, 850, 93, fill=GRID)
        c.create_line(581, 116, 581, 469, fill=GRID)
        self.text(606, 133, "TIEMPO DEL PROYECTO", SUBTLE, 12, bold=True, tag="time_label")
        self.text(606, 236, "ID", SUBTLE, 13, mono=True)
        for x, name in zip((679, 735, 791), "XYZ", strict=True):
            self.text(x, 236, name, SUBTLE, 13, anchor="center", mono=True)
        self.text(606, 434, "Trayectorias de ejemplo", TEXT, 15, bold=True)
        self.text(606, 458, "Ciclo de 16 s  ·  Coordenadas XYZ", SUBTLE, 13)
        self.text(30, 511, "Esperando al reloj", SUBTLE, 14, tag="status")
        self.text(606, 176, "--.--- s", TEXT, 32, tag="time", mono=True)
        c.create_line(30, 488, 850, 488, fill=GRID)
        self.toggle = tk.Button(
            root,
            text="Probar sin audio",
            command=self.switch,
            font=("Segoe UI", -14, "bold"),
            bg="#263744",
            fg=TEXT,
            activebackground=MINT,
            activeforeground=BG,
            relief="flat",
            cursor="hand2",
            borderwidth=0,
            padx=12,
            pady=5,
        )
        c.create_window(850, 516, anchor="e", window=self.toggle)
        for k in range(-4, 5):
            tint = "#426075" if k == 0 else GRID
            for a, b in [((-1, k / 4, 0), (1, k / 4, 0)), ((k / 4, -1, 0), (k / 4, 1, 0))]:
                c.create_line(*project(*a), *project(*b), fill=tint)
        for x, y, z, name in [(1.08, 0, 0, "X"), (0, 1.14, 0, "Y"), (0, 0, 1.18, "Z")]:
            self.text(*project(x, y, z), name, SUBTLE, 13, anchor="center", bold=True)
        c.create_line(*project(0, 0, 0), *project(0, 0, 1.05), fill="#537184", dash=(4, 4))
        for i, obj in enumerate(self.scene.objects):
            y = 274 + i * 50
            self.text(608, y, obj.label, obj.color, 16, bold=True)
            self.text(655, y, "     -      -      -", TEXT, 15, mono=True, tag=f"xyz{i}")
            coords = [value for xyz in obj.points for value in project(*xyz)]
            c.create_line(*coords, fill=obj.color, dash=(2, 6), width=1)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def text(self, x, y, value, color, size, *, bold=False, mono=False, anchor="w", tag="fixed"):
        font = ("Consolas" if mono else "Segoe UI", -size, "bold" if bold else "normal")
        self.canvas.create_text(x, y, text=value, fill=color, font=font, anchor=anchor, tags=tag)

    def switch(self):
        self.preview = time.perf_counter_ns() if self.preview is None else None
        self.canvas.itemconfigure(
            "time_label", text="TIEMPO SIMULADO" if self.preview is not None else "TIEMPO DEL PROYECTO"
        )
        self.toggle.configure(text="Volver a Audatown" if self.preview is not None else "Probar sin audio")
        self.player.reset()

    def read(self):
        if self.preview is not None:
            return Frame("output_estimate", time.perf_counter_ns() - self.preview, "playing")
        f = self.clock.sample()
        if (
            f.quality == "offline"
            and time.perf_counter() >= self.reopen
            and (self.pending is None or self.pending.done())
        ):
            self.pending = self.worker.submit(self.clock.reconnect)
            self.reopen = time.perf_counter() + 1
        return f

    def draw(self, frame):
        c = self.canvas
        pose = self.player.update(frame)
        c.delete("moving")
        if self.preview is not None:
            status = "Simulación local sin audio  ·  Tiempo de demostración"
        elif pose and pose.held:
            status = "Transición  ·  Conservando la última pose"
        elif pose:
            state = {"stopped": "Cursor", "playing": "Reproducción", "paused": "Pausa"}[frame.state]
            status = f"Audatown 4  ·  {state}  ·  Tramo {frame.epoch}  ·  {self.clock.backend}"
        elif frame.quality == "offline":
            status = "Sin conexión  ·  Abre Audatown 4 con AudioControl"
        elif frame.quality == "no_project":
            status = "Abre un proyecto de audio en la primera ventana de Audatown"
        else:
            status = "Sin posición de salida disponible"
        c.itemconfigure("status", text=status)
        c.itemconfigure("time", text=f"{pose.frame.seconds:.3f} s" if pose else "--.--- s")
        for i, obj in enumerate(self.scene.objects):
            if pose is None:
                c.itemconfigure(f"xyz{i}", text="     -      -      -")
                continue
            x, y, z = pose.points[i]
            c.itemconfigure(f"xyz{i}", text=f"{x:+6.3f} {y:+6.3f} {z:+6.3f}")
            px, py = project(x, y, z)
            _, floor = project(x, y, 0)
            c.create_line(px, py, px, floor, fill=obj.color, dash=(3, 3), tags="moving")
            c.create_oval(px - 5, floor - 2, px + 5, floor + 2, outline=obj.color, tags="moving")
            c.create_oval(
                px - 13, py - 13, px + 13, py + 13, fill=obj.color, outline=BG, width=2, tags="moving"
            )
            self.text(px, py, obj.label, BG, 11, anchor="center", bold=True, tag="moving")

    def tick(self):
        # Única lectura para todos los objetos del fotograma.
        self.draw(self.read())
        self.timer = self.root.after(16, self.tick)

    def close(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
        self.worker.shutdown(wait=True, cancel_futures=True)
        self.root.destroy()


def main():
    with Clock() as clock:
        root = tk.Tk()
        viewer = Viewer(root, clock)
        viewer.tick()
        root.mainloop()


if __name__ == "__main__":
    main()
