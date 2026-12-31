# SPDX-License-Identifier: GPL-3.0-only
"""Measure a synthetic two-hour position cache. No media files, renderer, editor, DSP or NAS."""

import json
import statistics
import struct
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "python"))
from audatown.adm_osc import AdmOsc
from audatown.omniphony import Omniphony
from audatown.spatial import SpatialScene


def run(folder):
    rate, seconds, hz, tracks = 48000, 2 * 3600, 24, 16
    count = hz * seconds + 1
    objects = [
        {"id": str(i), "label": f"ID: {i}", "color": "#599CED", "count": count}
        for i in range(10, 10 + tracks)
    ]
    header = json.dumps(
        {
            "version": 1,
            "rate": rate,
            "duration": seconds * rate,
            "coordinates": "ADM",
            "interpolation": "guarded",
            "objects": objects,
        }
    ).encode()
    file = folder / "test.acscene"
    with file.open("xb") as fp:
        fp.write(b"ACSCENE1" + struct.pack("<I", len(header)) + header)
        row = bytearray(count * 20)
        for i in range(count):
            struct.pack_into(
                "<Qfff",
                row,
                20 * i,
                i * (rate // hz),
                i % 24 / 24.0,
                (i // 24) % 8 / 8.0,
                0.5,
            )
        for _ in objects:
            fp.write(row)
    start = time.perf_counter()
    with SpatialScene(file, preview_all=True) as scene:
        load = time.perf_counter() - start
        assert scene.duration == seconds * rate
        studio = Omniphony()
        adm = AdmOsc([t.id for t in scene.tracks])
        result = dict(
            sizeBytes=file.stat().st_size,
            positions=count * tracks,
            openSeconds=round(load, 4),
        )
        for mode in ("play", "seek"):
            measurements = []
            for n in range(5000):
                # 120 Hz in order, and deterministic jumps across the entire cache.
                ns = (
                    n * 1_000_000_000 // 120
                    if mode == "play"
                    else (n * 7919 * 1000003) % (seconds * 10**9)
                )
                before = time.perf_counter_ns()
                frame = scene.frame(ns)
                payload = json.dumps(frame, separators=(",", ":"), allow_nan=False)
                packets = studio.packets(frame)
                standard = adm.packet(frame)
                measurements.append((time.perf_counter_ns() - before) / 1000)
                assert (
                    len(frame["objects"]) == tracks
                    and len(payload) > 100
                    and packets
                    and standard
                )
            samples = sorted(measurements)
            result[mode] = dict(
                medianUs=round(statistics.median(samples), 1),
                p99Us=round(samples[4949], 1),
                overPeriod=sum(x > 1e6 / 120 for x in samples),
            )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        run(Path(work))
