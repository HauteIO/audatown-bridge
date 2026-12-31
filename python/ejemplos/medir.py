# SPDX-License-Identifier: GPL-3.0-only
"""Mide la lectura y la cobertura durante la reproducción sin enviar órdenes."""

import argparse
import math
import statistics
import time
from collections import Counter

from audatown import Clock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fps", type=float, default=240, help="Frecuencia de consulta solicitada.")
    parser.add_argument("--seconds", type=float, default=5, help="Duración en segundos.")
    parser.add_argument("--lead-ms", type=float, default=0, help="Adelanto de presentación en ms.")
    parser.add_argument("--backend", choices=("auto", "python", "rust"), default="auto")
    args = parser.parse_args()
    if not 1 <= args.fps <= 2000 or not 0.1 <= args.seconds <= 600 or not -1000 <= args.lead_ms <= 1000:
        parser.error("Se admiten de 1 a 2000 Hz, de 0,1 a 600 segundos y un ajuste de hasta 1000 ms.")
    costs = []
    counts = Counter()
    with Clock(backend=args.backend) as clock:
        if clock.sample().quality == "offline":
            raise SystemExit("Abre Audatown con audio y activa la reproducción antes de medir.")
        print(f"Lector {clock.backend} · {args.seconds:g} s · {args.fps:g} Hz · ajuste {args.lead_ms:g} ms")
        period = 1 / args.fps
        start = deadline = time.perf_counter()
        while True:
            delay = deadline - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            if time.perf_counter() - start >= args.seconds:
                break
            before = time.perf_counter_ns()
            sample = clock.sample(lead_ms=args.lead_ms)
            costs.append(time.perf_counter_ns() - before)
            counts[sample.quality] += 1
            deadline += period
            now = time.perf_counter()
            if deadline < now:
                deadline += (math.floor((now - deadline) / period) + 1) * period
        elapsed = time.perf_counter() - start
        if not costs:
            raise SystemExit("No se pudieron tomar muestras dentro del plazo.")
        n = len(costs)
        costs.sort()
        print(f"{n} lecturas · {n / elapsed:.1f} Hz de media · {clock.contentions} colisiones")
        print(
            f"Mediana {statistics.median(costs) / 1000:.1f} µs · P99 {costs[math.ceil(0.99 * n) - 1] / 1000:.1f} µs"
        )
        print(f"Con posición de salida {100 * counts['output_estimate'] / n:.2f} %")
        print(dict(counts))
        if counts["cursor"]:
            print("Hay lecturas con el editor en reposo o pausa. Repite durante reproducción continua.")
        print("El coste mide solo la consulta local. El desfase audiovisual requiere otra medición.")


if __name__ == "__main__":
    main()
