# SPDX-License-Identifier: GPL-3.0-only
"""Test the installed wheel and examples on a disposable editor, without MCP."""
from argparse import ArgumentParser
from pathlib import Path
import subprocess
import sys
import time

from audatown import Audatown, Clock, Scene, ScenePlayer

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent / "tests/editor_fixture.py"
PY = [sys.executable, "-I", "-B", "-X", "utf8"]


def check_stream(clock, session_id, project_id):
    deadline = time.monotonic() + 6
    first = None
    while time.monotonic() < deadline:
        f = clock.sample()
        if f.state == "playing" and f.quality == "output_estimate":
            assert f.project_rate_hz == 48000
            assert str(f.session_id) == session_id and str(f.project_id) == project_id
            if first is None:
                first = f
            elif f.time_ns > first.time_ns and f.segment == first.segment:
                return f
        time.sleep(0.01)
    raise RuntimeError(f"No advancing playback on the {clock.backend} reader")


def check(folder, native):
    session = folder / "session.ac"
    clock_path = folder / "session.ac.clock"
    assert session.is_file() and clock_path.is_file()
    client = Audatown(session, timeout=10)
    info = client.session()
    assert info["durationNs"] == "45000000000" and "transport" in info["grants"]
    assert client.bridge_info()["projectRateHz"] == 48000
    tracks = client.tracks()
    assert len(tracks) == 1 and len(client.clips(tracks[0]["trackId"])) == 1
    assert client.transport()["state"] == "stopped"
    print("Private 48 kHz project, one track and one clip", flush=True)
    identity = info["sessionId"], info["projectId"]
    after = client.events()["next"]
    for backend in (("python", "rust") if native else ("python",)):
        with Clock(clock_path, backend=backend) as clock:
            assert clock.backend == backend
            client.seek("2.5")
            cursor = clock.wait_for_cursor(state="stopped", timeout=5)
            assert abs(cursor.seconds - 2.5) <= 1 / 48000
            client.play(3.0)
            frame = check_stream(clock, *identity)
            scene = Scene.load(HERE / "ejemplos/escena.json")
            pose = ScenePlayer(scene, repeat=True).update(frame)
            assert pose and len(pose.points) == len(scene.objects) > 0
            client.pause()
            assert clock.wait_for_cursor(state="paused", timeout=5).time_ns is not None
            client.resume()
            check_stream(clock, *identity)
            client.stop()
            clock.wait_for_cursor(state="stopped", timeout=5)
            print(backend, "seek, play, XYZ, pause, resume and stop passed", flush=True)
    events = client.events(after=after)
    assert events["items"] and not events["gap"]
    local = ["--session", session]
    for script, args, expected in [
        ("inspect_project", local, "Duration"),
        ("follow_clock", ["--clock", clock_path, "--scene", "--seconds", "0.5"], "("),
        ("events", [*local, "--seconds", "0.5"], "Watching"),
        ("transport", local, "stopped"),
        ("transport", [*local, "--play", "2.5"], "Play operation"),
        ("transport", [*local, "--stop"], "Stop operation"),
    ]:
        out = subprocess.check_output(PY + [HERE / "examples" / (script + ".py"), *args],
                                      timeout=20, text=True, encoding="utf-8")
        assert expected in out, script
    assert client.transport()["state"] == "stopped"
    print("Events and all four English examples passed", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="Staged portable folder")
    parser.add_argument("folder", type=Path, help="New folder for this test")
    parser.add_argument("--plugins", type=Path, required=True, help="Folder containing qoffscreen.dll")
    parser.add_argument("--with-rust", action="store_true", help="Also test the optional native reader")
    a = parser.parse_args()
    folder = a.folder.resolve()
    editor = a.app.resolve() / "bin/Audatown4.exe"
    assert editor.is_file() and (a.plugins / "qoffscreen.dll").is_file() and FIXTURE.is_file()
    folder.mkdir(parents=True, exist_ok=False)
    case = folder / "private"
    process = subprocess.Popen(PY + [FIXTURE, editor, case, "--access", "transport",
                                     "--plugins", a.plugins.resolve(), "--hz", "48000"])
    try:
        until = time.monotonic() + 195
        while not (case / "ready").is_file():
            if process.poll() is not None or time.monotonic() > until:
                raise RuntimeError("The private test project failed to open")
            time.sleep(0.1)
        check(case, a.with_rust)
    finally:
        if case.is_dir() and process.poll() is None:
            (case / "finish").touch()
        status = process.wait(timeout=25)
        if status and sys.exc_info()[0] is None:
            raise RuntimeError(f"Editor fixture exited with status {status}")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run these tests without Python optimization flags")
    main()
