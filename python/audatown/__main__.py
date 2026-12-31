# SPDX-License-Identifier: GPL-3.0-only
"""Uso directo con python -m audatown."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import Audatown, AudatownError, Clock, __version__


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="audatown", description="Audatown 4 · Control local y reloj")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--session", type=Path, help="Ruta especial a sesion.ac para las órdenes.")
    sub = p.add_subparsers(dest="action", metavar="orden")
    clock = sub.add_parser("clock", help="Seguir el reloj local de solo lectura.")
    clock.add_argument("--path", type=Path, help="Ruta de sesion.ac.clock en otra sesión.")
    clock.add_argument("--seconds", type=float, default=10, help="Duración en segundos. Por defecto, 10.")
    clock.add_argument("--fps", type=float, default=10, help="Consultas por segundo.")
    clock.add_argument("--backend", choices=("auto", "python", "rust"), default="auto")
    clock.add_argument("--lead-ms", type=float, default=0, help="Ajuste de presentación en milisegundos.")
    clock.add_argument("--json", action="store_true", help="Una lectura JSON por línea.")
    for name, description in (
        ("session", "Sesión, permisos y transporte."),
        ("transport", "Estado y selección."),
        ("info", "Versión del puente, frecuencia e intervalos."),
        ("tracks", "Pistas del proyecto."),
        ("effects", "Catálogo de efectos."),
        ("commands", "Descriptores de órdenes, solo consulta."),
        ("loop", "Límites del bucle."),
        ("pause", "Pausar."),
        ("resume", "Reanudar."),
        ("stop", "Detener."),
        ("clear-loop", "Eliminar el bucle en reposo."),
    ):
        sub.add_parser(name, help=description)
    sub.add_parser("events", help="Consultar eventos.").add_argument("--after", default="0")
    sub.add_parser("operation", help="Consultar una operación.").add_argument("operation_id")
    sub.add_parser("clips", help="Clips de una pista.").add_argument("track_id")
    sub.add_parser("select-track", help="Seleccionar una pista.").add_argument("track_id")
    sub.add_parser("seek", help="Mover el cursor en reposo.").add_argument("seconds")
    sub.add_parser("play", help="Reproducir desde el cursor o un instante.").add_argument(
        "seconds", nargs="?"
    )
    for name, desc in (("select", "Seleccionar un intervalo."), ("set-loop", "Crear un bucle en reposo.")):
        region = sub.add_parser(name, help=desc)
        region.add_argument("start")
        region.add_argument("end")
    return p


def _monitor(args: argparse.Namespace) -> None:
    if args.session and args.path:
        raise ValueError("Para el reloj indica solo --path.")
    path = args.path
    if args.session is not None:
        path = args.session.with_name(args.session.name + ".clock")
    with Clock(path, backend=args.backend) as clock:
        if not args.json:
            print(f"Reloj de Audatown 4 · solo lectura · {clock.backend} · Ctrl+C para terminar")
        for frame in clock.frames(args.fps, duration=args.seconds, lead_ms=args.lead_ms):
            if args.json:
                print(json.dumps(frame._asdict(), separators=(",", ":")), flush=True)
            else:
                if frame.seconds is not None:
                    text = f"{frame.seconds:13.6f} s   {frame.state:<10}   {frame.quality:<16}   tramo {frame.epoch}"
                elif frame.quality == "offline":
                    text = "Esperando a Audatown 4. Comprueba AudioControl en Preferencias > General."
                elif frame.quality == "no_project":
                    text = "Abre audio en la primera ventana de Audatown."
                else:
                    text = f"Sin posición de salida · {frame.quality}"
                print(f"\r{text:<85}", end="", flush=True)
        if not args.json:
            print()


def _control(a: Audatown, args: argparse.Namespace):
    route = {
        "session": a.session,
        "transport": a.transport,
        "tracks": a.tracks,
        "effects": a.effects,
        "commands": a.commands,
        "info": a.bridge_info,
        "loop": a.loop,
        "pause": a.pause,
        "resume": a.resume,
        "stop": a.stop,
        "clear-loop": a.clear_loop,
        "play": lambda: a.play(args.seconds),
        "seek": lambda: a.seek(args.seconds),
        "select": lambda: a.select(args.start, args.end),
        "set-loop": lambda: a.set_loop(args.start, args.end),
        "select-track": lambda: a.select_track(args.track_id),
        "clips": lambda: a.clips(args.track_id),
        "events": lambda: a.events(args.after),
        "operation": lambda: a.operation(args.operation_id),
    }
    return route[args.action]()


def main(argv: list[str] | None = None) -> int:
    p = _parser()
    args = p.parse_args(argv)
    if args.action is None:
        p.print_help()
        return 0
    try:
        if args.action == "clock":
            _monitor(args)
        else:
            body = _control(Audatown(args.session), args)
            print(json.dumps(body, ensure_ascii=not sys.stdout.isatty(), indent=2))
    except KeyboardInterrupt:
        return 130
    except (AudatownError, OSError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
