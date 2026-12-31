# SPDX-License-Identifier: GPL-3.0-only
"""Integration tests must create an isolated editor. Never attach to a user's session."""

import contextlib
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]


@contextlib.contextmanager
def editor(app: Path, folder: Path, plugins: Path, access: str = "audio", channels: int = 1, hz: int = 48000, empty: bool = False):
    if folder.exists() or not (plugins / "qoffscreen.dll").is_file() or not __debug__:
        raise ValueError("Choose a fresh workspace and a Qt offscreen installation.")
    proc = subprocess.Popen([
        sys.executable, "-I", "-B", "-X", "utf8", ROOT / "tests/editor_fixture.py",
        app / "bin/Audatown4.exe", folder, "--plugins", plugins, "--access", access,
        "--hz", str(hz), "--channels", str(channels), *(["--empty"] if empty else []),
    ])
    try:
        until = time.monotonic() + 210
        while not (folder / "ready").exists() and proc.poll() is None and time.monotonic() < until:
            time.sleep(0.1)
        if not (folder / "ready").is_file() or proc.poll() is not None:
            raise RuntimeError(f"Fixture startup failed, inspect {folder.name}/runtime.log")
        yield folder / "session.ac"
    finally:
        if proc.poll() is None and folder.exists():
            (folder / "finish").touch()
        status = proc.wait(timeout=45)
        if status and sys.exc_info()[0] is None:
            raise RuntimeError(f"Editor fixture exited with status {status}")
