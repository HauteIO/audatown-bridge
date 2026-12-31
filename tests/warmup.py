# SPDX-License-Identifier: GPL-3.0-only
"""Let this editor index its bundled plug-ins before the timed Testflow import."""

import json
import os
from pathlib import Path
import subprocess
import time


def prepare_plugins(editor, folder, profile, plugins):
    # Testflow starts on a fixed timer. On a slow first launch that timer
    # can fire from the importer's own event pump and suspend WAV import.
    # Open an empty private profile first and use only its plug-in index.
    base = folder / "warmup"
    base.mkdir()
    cache_profile = base / "profile"
    prefs = cache_profile / "AppData/Audatown/Audatown4AudioControl.ini"
    prefs.parent.mkdir(parents=True)
    prefs.write_text("[AudioControl]\nStartup=0\n", encoding="ascii")
    cache = cache_profile / "AppData/known_audio_plugins.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith("AUDIOCONTROL_")}
    env.update(AUDIOCONTROL_PROFILE=str(cache_profile), LOCALAPPDATA=str(base),
               APPDATA=str(base / "Roaming"), TEMP=str(base), TMP=str(base),
               AU_QT_QPA_PLATFORM="offscreen", QT_QPA_PLATFORM="offscreen",
               AU_ALLOW_MULTIPLE_PROCESSES="1", QT_QUICK_BACKEND="software")
    if plugins:
        env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    script = Path(__file__).absolute().with_name("hold.js")
    with (base / "startup.log").open("wb") as stream:
        proc = subprocess.Popen(
            [editor, "--debug", "--test-case", script], cwd=editor.parent,
            stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, env=env,
            startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            expected = {p.name.casefold() for p in (editor.parent / "nyquist-plug-ins").glob("*.ny")}
            start = time.monotonic()
            deadline = start + 75
            while time.monotonic() < deadline and proc.poll() is None:
                try:
                    # The editor writes an intermediate registry for each
                    # discovered plug-in. A nonempty file is not sufficient.
                    contents = cache.read_bytes()
                    records = json.loads(contents)["plugins"]
                    found = {Path(p.get("path", "")).name.casefold() for p in records}
                    if (records and expected <= found and time.monotonic() - start > 5
                            and time.time() - cache.stat().st_mtime > 0.9):
                        dest = profile / "AppData/known_audio_plugins.json"
                        assert not dest.exists() and dest.resolve().is_relative_to(folder.resolve())
                        dest.write_bytes(contents)
                        return
                except (FileNotFoundError, json.JSONDecodeError, KeyError):
                    pass
                time.sleep(0.1)
            raise RuntimeError("The isolated editor did not build its plug-in index")
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=15)
