# SPDX-License-Identifier: GPL-3.0-only
"""Test the official unmodified Windows release in passive mode, in an isolated profile."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]
from audatown import Audatown
from audatown.spatial import SpatialScene
from isolated import editor


def digest(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


@contextlib.contextmanager
def process(args, **kwargs):
    with subprocess.Popen(args, **kwargs) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


@contextlib.contextmanager
def studio(binary, folder):
    config = folder / "studio-config"
    config.mkdir()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    # Studio stops refreshing an idle scene. Capture even the last repaint when
    # all objects disappear, and let the packet-rate meter settle at startup.
    command = [
        binary,
        "--listen-only",
        "--listen-port",
        str(port),
        "--stats-interval",
        "0.001",
    ]
    local = dict(
        os.environ,
        OMNIPHONY_CONFIG_DIR=str(config),
        LOCALAPPDATA=str(config),
        APPDATA=str(config),
        HOME=str(config),
        USERPROFILE=str(config),
        RUST_LOG="info",
    )
    hide = subprocess.STARTUPINFO()
    hide.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    hide.wShowWindow = subprocess.SW_HIDE
    logfile = folder / "studio.log"
    with (
        logfile.open("wb") as fp,
        process(
            command,
            cwd=binary.parent,
            env=local,
            stdout=fp,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            startupinfo=hide,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as proc,
    ):

        def see(count, timeout=9):
            start = time.monotonic()
            offset = logfile.stat().st_size
            while proc.poll() is None and time.monotonic() - start < timeout:
                lines = logfile.read_bytes()[offset:].decode("utf-8", "replace")
                matches = re.findall(
                    r"stats t=\S+ fps=(\S+) .*?osc_pkt_s=(\d+) objects=(\d+) ", lines
                )
                for fps, pps, total in matches:
                    if int(total) == count and int(pps) > 0:
                        print(
                            "Studio reports",
                            count,
                            "objects,",
                            fps,
                            "fps,",
                            pps,
                            "OSC packets/s",
                            flush=True,
                        )
                        return
                time.sleep(0.06)
            raise AssertionError(
                f"Expected {count} objects, Studio exit={proc.poll()}, inspect studio.log"
            )

        yield f"127.0.0.1:{port}", see


def run(args, session):
    client = Audatown(session, timeout=10)
    controls, audio = client.controls(), client.audio()
    state = controls.snapshot()
    track = controls.bind(state, state["tracks"][0]["id"])["key"]
    other = audio.apply(audio.transaction().duplicate_track(track).preview())["edits"][
        0
    ]["newKey"]
    client.seek(1)
    with SpatialScene(args.scene, preview_all=True) as scene:
        visible = scene.frame(10**9)["objects"]
        first, second = (row["id"] for row in visible[:2])
        assert len(visible) > 2 and not scene.linked
        offset_ms = max(0, int((scene.duration / scene.rate - 25) * 1000))
    keys = [track, other]
    if args.all_linked:
        assert len(visible) <= 32, "Use a short fixture with at most 32 objects."
        while len(keys) < len(visible):
            with audio.transaction() as tx:
                for source in keys[: len(visible) - len(keys)]:
                    tx.duplicate_track(source)
                edits = audio.apply(tx.preview())["edits"]
            keys.extend(item["newKey"] for item in edits)
        assert len(keys) == len(set(keys)) == len(controls.snapshot()["tracks"])
    binary = args.app / "AudioControlAPI.exe"
    initial = digest(args.studio)
    with studio(args.studio, args.folder) as (destination, see):
        common = [
            binary,
            "--session",
            session,
            "serve",
            "--port",
            "0",
            "--hz",
            "120",
            "--scene",
            args.scene,
            "--omniphony-to",
            destination,
        ]

        @contextlib.contextmanager
        def relay(*options, seconds=17):
            with process(
                [*common, *options, "--seconds", str(seconds), "--follow-stdin"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as proc:
                result = json.loads(proc.stdout.readline())
                assert result.get("ok"), result
                assert result["omniphony"][0] == "127.0.0.1"
                yield result
                _, err = proc.communicate(input=b"\n", timeout=5)
                assert proc.returncode == 0, err[:300]

        with relay("--preview-all", seconds=14):
            client.play(1)
            see(len(visible), timeout=12)
            time.sleep(2)
            see(len(visible))
            client.stop()
            client.seek(1)
        with relay("--bind", f"{first}={track}", "--bind", f"{second}={other}"):
            see(2)
            client.play(1)
            see(2)
            for key, name, on, expected in [
                (track, "mute", True, 1),
                (other, "mute", True, 0),
                (track, "mute", False, 1),
                (other, "mute", False, 2),
                (other, "solo", True, 1),
                (other, "solo", False, 2),
            ]:
                controls.mix(controls.snapshot(), key, name, on)
                see(expected)
            client.stop()
            client.seek(0.75)
            see(2)
        if args.all_linked:
            binds = []
            for row, key in zip(visible, keys, strict=True):
                binds.extend(["--bind", row["id"] + "=" + key])
            with relay(
                *binds, "--require-match", "--scene-offset-ms", str(offset_ms)
            ) as info:
                assert info["scene"]["matched"] == len(keys)
                client.play(1.5)
                see(len(keys))
                time.sleep(3)
                see(len(keys))
                controls.mix(controls.snapshot(), track, "mute", True)
                see(len(keys) - 1)
                controls.mix(controls.snapshot(), other, "solo", True)
                see(1)
                controls.mix(controls.snapshot(), other, "solo", False)
                controls.mix(controls.snapshot(), track, "mute", False)
                see(len(keys))
                client.stop()
                print(
                    "All tracks linked",
                    len(keys),
                    "scene offset ms",
                    offset_ms,
                    flush=True,
                )
    assert digest(args.studio) == initial
    print(
        "Passive Studio, play, seek, mute, solo, unchanged SHA-256", initial, flush=True
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("app", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--plugins", type=Path, required=True)
    p.add_argument("--studio", type=Path, required=True)
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--all-linked", action="store_true")
    opt = p.parse_args()
    opt.studio = opt.studio.resolve(strict=True)
    opt.folder.mkdir(parents=True)
    with editor(opt.app, opt.folder / "editor", opt.plugins) as descriptor:
        run(opt, descriptor)
