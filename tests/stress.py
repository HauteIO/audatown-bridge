# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import sys, time, json, subprocess, threading, collections, statistics

import argparse

src = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(src / "clients"))
import acwire as ac
import audioctl as c

parser = argparse.ArgumentParser(description="Measure the timeline while command clients are active.")
parser.add_argument("app", type=Path, help="Portable AudioControl folder")
parser.add_argument("folder", type=Path, help="A new test directory")
parser.add_argument(
    "--plugins", type=Path, required=True, help="Qt platforms folder containing qoffscreen.dll"
)
parser.add_argument("--seconds", type=int, default=120)
args = parser.parse_args()
app = args.app.absolute()
w = args.folder.absolute()
w.mkdir(parents=True)
platform = args.plugins.absolute()
assert (platform / "qoffscreen.dll").exists()
editor = app / "bin/Audatown4.exe"
client = app / "AudioControlAPI.exe"
probe = app / "AudioClockProbe.exe"
d = w / "fixture"
duration = args.seconds
assert 15 <= duration <= 600 and not d.exists()
f = d / "session.ac"
p = subprocess.Popen(
    [
        sys.executable,
        "-I",
        "-B",
        "-X",
        "utf8",
        src / "tests/editor_fixture.py",
        editor,
        d,
        "--plugins",
        platform,
        "--access",
        "transport",
        "--hz",
        "48000",
    ]
)


def stats(values):
    a = sorted(values)
    return {
        "median": round(statistics.median(a), 3),
        "p99": round(a[int(0.99 * (len(a) - 1))], 3),
        "max": round(max(a), 3),
    }


try:
    until = time.monotonic() + 195
    while not (d / "ready").is_file() and p.poll() is None and time.monotonic() < until:
        time.sleep(0.12)
    assert (d / "ready").is_file()
    s = ac.load_session(f)

    def cmd(m, **args):
        r = c.observe(s, ac.invoke(s, m, args))
        assert r["ok"] and r["data"]["status"] == "observed", r

    cmd("loop.set", startNs="1500000000", endNs="11500000000")
    cmd("transport.seek", targetNs="1500000000", mode="play")
    time.sleep(0.6)
    stop = threading.Event()
    ctrl = []
    errors = []
    blocked = []

    def load():
        i = 0
        while not stop.is_set():
            try:
                if i % 150 == 25:
                    h = ac._connect(s, 2.0)
                    time.sleep(0.48)
                    ac.close(h)
                    blocked.append(i)
                t0 = time.perf_counter_ns()
                r = ac.data(s, "session.get")
                ctrl.append((time.perf_counter_ns() - t0) / 1e6)
                if r["transport"]["state"] != "playing":
                    errors.append(r["transport"]["state"])
            except Exception as e:
                errors.append(str(e)[:100])
            i += 1
            time.sleep(0.04)

    thread = threading.Thread(target=load)
    thread.start()
    try:
        with ac.open_clock(d / "session.ac.clock") as clock:
            reads = 0
            lat = []
            q = collections.Counter()
            lastns = 0
            oldepoch = None
            gap = bad = back = 0
            transitions = []
            deviations = []
            intervals = set()
            skipped = 0
            longest = 0
            missing = 0
            time0 = None
            pos0 = 0.0
            lastProgress = 0
            started = time.perf_counter()
            target = started
            while target - started < duration:
                now = time.perf_counter()
                if target > now:
                    time.sleep(target - now)
                t = time.perf_counter_ns()
                r = clock.sample()
                measured = time.perf_counter_ns()
                elapsed = (measured - t) / 1e3
                lat.append(elapsed)
                elapsed = measured / 1e9 - started
                if int(elapsed) // 15 != lastProgress:
                    lastProgress = int(elapsed) // 15
                    print(
                        round(elapsed, 1),
                        "sec",
                        q,
                        len(transitions),
                        "wraps",
                        len(ctrl),
                        "commands",
                        flush=True,
                    )
                q[r["quality"]] += 1
                reads += 1
                if r["quality"] == "output_estimate":
                    missing = 0
                    pos = int(r["positionNs"])
                    intervals.add(r["sequence"])
                    if r["gap"]:
                        gap += 1
                    if not (1500000000 <= pos <= 11500000000):
                        bad += 1
                    if oldepoch is not None and r["epoch"] != oldepoch:
                        transitions.append((round(elapsed, 4), lastns, pos))
                    elif oldepoch is not None and pos < lastns:
                        back += 1
                    if time0 is None:
                        time0 = elapsed
                        pos0 = pos
                    estimated = (pos - pos0) / 1e9 + 10 * len(transitions)
                    deviations.append(abs(estimated - (elapsed - time0)) * 1000)
                    lastns = pos
                    oldepoch = r["epoch"]
                else:
                    missing += 1
                    longest = max(missing, longest)
                target += 1 / 240
                while target + 1 / 240 < time.perf_counter():
                    skipped += 1
                    target += 1 / 240
            out = dict(
                seconds=duration,
                frequency=240,
                reads=reads,
                distinctIntervals=len(intervals),
                coverage=dict(q),
                mutexMisses=clock.contentions,
                readsUs=stats(lat),
                rendererSkippedDeadlines=skipped,
                consecutiveFallbacks=longest,
                gaps=gap,
                outsideLoop=bad,
                backwardsInSameEpoch=back,
                epochChanges=transitions,
                phaseMagnitudeVsStartMs=stats(deviations),
            )
    finally:
        stop.set()
        thread.join()
        cmd("transport.stop")
        cmd("loop.clear")
    out.update(
        requests=len(ctrl),
        requestMs=stats(ctrl),
        stalledClients=len(blocked),
        commandErrors=errors,
        overflow=ac.invoke(s, "bridge.info")["data"]["dropped"],
    )
    print(out, flush=True)
    (w / "report.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    assert not errors and not bad and not back and len(transitions) >= duration // 10 - 1
finally:
    if d.exists() and p.poll() is None:
        (d / "finish").touch()
    status = p.wait(timeout=25)
    if status and sys.exc_info()[0] is None:
        raise RuntimeError(f"Editor fixture exited with status {status}")
