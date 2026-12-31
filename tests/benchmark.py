# SPDX-License-Identifier: GPL-3.0-only
"""Measure a real, local silent test. No physical latency claims."""

from __future__ import annotations
from pathlib import Path
import collections, json, statistics, sys, time, threading

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "clients"))
import acwire as ac
import audioctl


def stats(values):
    seq = sorted(values)
    return dict(
        median=round(statistics.median(seq), 3),
        p95=round(seq[int((len(seq) - 1) * 0.95)], 3),
        p99=round(seq[int((len(seq) - 1) * 0.99)], 3),
        max=round(seq[-1], 3),
    )


def run(path, hz=240, duration=8):
    session = ac.load_session(path / "session.ac")

    def call(m, **a):
        r = audioctl.observe(session, ac.invoke(session, m, a))
        assert r["ok"] and r["data"].get("status", "observed") == "observed", (m, r)
        return r["data"]

    info = call("session.get")
    assert info["transport"]["state"] == "stopped" and info["durationNs"] == "45000000000"
    track = call("tracks.list")["items"]
    assert len(track) == 1 and track[0]["name"].startswith("Prueba reloj ")
    assert "transport" in info["grants"]
    out = dict(
        registered=call("bridge.info")["registeredCommands"], projectHz=call("bridge.info")["projectRateHz"]
    )
    latencies = []
    for i in range(60):
        start = time.perf_counter_ns()
        assert ac.request(session, "session.get")["ok"]
        latencies.append((time.perf_counter_ns() - start) / 1e6)
    out["session_get_ms"] = stats(latencies)
    with ac.ClockReader(session) as reader:

        def sample(seconds, main=False):
            times = []
            positions = []
            sequences = set()
            streams = set()
            loops = set()
            qualities = collections.Counter()
            periods = []
            latency = set()
            rates = set()
            epoch_changes = []
            starts = []
            old = None
            bad = 0
            gap = 0
            backwards = 0
            cross = 0
            last = 0
            missing = 0
            nextTick = base = time.perf_counter()
            st = nextTick
            before = reader.contentions
            while nextTick < base + seconds:
                pause = nextTick - time.perf_counter()
                if pause > 0:
                    time.sleep(pause)
                t0 = time.perf_counter_ns()
                r = reader.sample()
                elapsed = (time.perf_counter_ns() - t0) / 1000.0
                times.append(elapsed)
                t = time.perf_counter() - base
                if starts:
                    periods.append((t - starts[-1]) * 1000.0)
                starts.append(t)
                quality = r["quality"]
                qualities[quality] += 1
                if quality == "output_estimate":
                    pos = int(r["positionNs"]) / 1e9
                    if old is not None and r["epoch"] != old["epoch"]:
                        epoch_changes.append([round(t, 4), round(last, 6), round(pos, 6)])
                    elif old is not None and pos < last:
                        backwards += 1
                    if main and 15.0 < pos < 24.0:
                        cross += 1
                    if r["gap"]:
                        gap += 1
                    if r["loop"]:
                        loops.add(tuple(r["loop"]))
                        lo, hi = map(int, r["loop"])
                        if not lo <= int(r["positionNs"]) <= hi:
                            bad += 1
                    old = r
                    last = pos
                    sequences.add(r["sequence"])
                    streams.add(r["streamId"])
                    positions.append((t, pos))
                    latency.add(float(r["latencyNs"]) / 1e6)
                    rates.add(r["deviceRateHz"])
                nextTick += 1 / hz
                while nextTick + 1 / hz < time.perf_counter():
                    nextTick += 1 / hz
                    missing += 1
            assert positions and not cross and not backwards and not bad, (cross, backwards, bad)
            return dict(
                targetHz=hz,
                elapsed_s=round(time.perf_counter() - st, 4),
                reads=len(times),
                uniqueIntervals=len(sequences),
                states=dict(qualities),
                streams=len(streams),
                clock_read_us=stats(times),
                frame_period_ms=stats(periods),
                contentions=reader.contentions - before,
                missedReaderPeriods=missing,
                epochTransitions=epoch_changes,
                reportedLatencyMs=sorted(latency),
                deviceHz=sorted(rates),
                loopNs=sorted(loops),
                gapReadings=gap,
                backwardsWithoutBreak=backwards,
                interpolationsAcrossSeek=cross,
                firstSeconds=round(positions[0][1], 5),
                lastSeconds=round(positions[-1][1], 5),
            )

        call("transport.seek", mode="play", targetNs="1000000000")
        try:
            time.sleep(0.45)
            out["continuous"] = sample(duration)
            assert out["continuous"]["states"]["output_estimate"] >= 0.7 * out["continuous"]["reads"]
            raised = []

            def move():
                try:
                    time.sleep(0.65)
                    call("transport.seek", mode="play", targetNs="25000000000")
                except Exception as e:
                    raised.append(e)

            mover = threading.Thread(target=move)
            mover.start()
            out["seek"] = sample(1.7, True)
            mover.join()
            assert not raised and out["seek"]["streams"] >= 2, (raised, out["seek"])
            call("transport.pause")
            time.sleep(0.2)
            assert reader.sample()["state"] == "paused"
            call("transport.resume")
            time.sleep(0.32)
            assert call("transport.get")["state"] == "playing"
            call("transport.stop")
            call("loop.set", startNs="2000000000", endNs="2735000000")
            call("transport.seek", mode="play", targetNs="2000000000")
            time.sleep(0.4)
            out["loop"] = sample(2.6)
            assert len(out["loop"]["epochTransitions"]) >= 2 and out["loop"]["loopNs"], out["loop"]
        finally:
            call("transport.stop")
            call("loop.clear")
    final = call("bridge.info")
    out.update(dropped=final["dropped"], totalOutputIntervals=final["outputIntervals"])
    return out


if __name__ == "__main__":
    path = Path(sys.argv[1])
    result = run(
        path, int(sys.argv[2]) if len(sys.argv) > 2 else 240, int(sys.argv[3]) if len(sys.argv) > 3 else 8
    )
    (path / "benchmark.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result))
