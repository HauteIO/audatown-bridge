# SPDX-License-Identifier: GPL-3.0-only
"""Read the timeline without MCP or command credentials, using only the Windows clock."""

from pathlib import Path
import argparse
import sys
import time

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "clients"))
import acwire


def main():
    parser = argparse.ArgumentParser(description="Consultar el reloj desde una aplicación externa.")
    parser.add_argument("--clock", type=Path, help="Archivo sesion.ac.clock del lanzador")
    parser.add_argument("--lead-ms", type=float, default=0.0, help="Adelanto de presentación en ms")
    parser.add_argument("--seconds", type=int, default=5, choices=range(1, 601), metavar="1..600")
    args = parser.parse_args()
    # Open only once. Never send a control request per frame.
    with acwire.open_clock(args.clock) as reader:
        stop = time.monotonic() + args.seconds
        while time.monotonic() < stop:
            point = reader.sample(args.lead_ms)
            if point["quality"] == "output_estimate" or (
                point["quality"] == "cursor" and point["state"] in ("paused", "stopped")
            ):
                seconds = int(point["positionNs"]) / 1e9
                # Evaluate each object at this absolute time. Reset smoothing
                # buffers if epoch, streamId or projectId changed.
                print(f"{point['quality']:16} {seconds:12.6f} s  tramo {point['epoch']}")
            else:
                print("Sin intervalo disponible. Mantener el fotograma anterior.")
            # This example prints 10 times/second. Use the render callback in an app.
            time.sleep(0.1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(f"No se pudo leer el reloj. {error}")
