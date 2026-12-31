# SPDX-License-Identifier: GPL-3.0-only
"""Isolated test fixture. Targets one newly started, silent Audatown build only."""

import argparse, json, sys, time, subprocess, wave
from pathlib import Path

src = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(src / "tests"))
from warmup import prepare_plugins
sys.path.insert(0, str(src / "clients"))
import acwire as ac
import audioctl


def start(editor, path, plugins, access, hz, case=None, reopen_test=False, channels=1, empty=False):
    if path.exists():
        raise FileExistsError("Choose a fresh temporary directory for the test.")
    path.mkdir(parents=True)
    prefs = path / "profile/AppData/Audatown/Audatown4AudioControl.ini"
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_text(f"[SamplingRate]\nDefaultProjectSampleRate={hz}\n", encoding="ascii")
    prepare_plugins(editor, path, path / "profile", plugins)
    if empty:
        file = None
    elif reopen_test:
        # Only the project created by the extension test in the same run.
        file = path.parent / "edit/Edición de prueba.aup4"
        if (access != "read" or path.name != "reopen" or not file.is_file()
                or not file.resolve().is_relative_to(path.parent.resolve())):
            raise ValueError("Invalid private test project")
    else:
        file = path / f"Prueba reloj {hz} Hz.wav"
        with wave.open(str(file), "wb") as w:
            w.setparams((channels, 2, hz, 0, "NONE", "not compressed"))
            w.writeframes(bytes(hz * 45 * 2 * channels))
    env = dict(
        LOCALAPPDATA=str(path / "Local"),
        APPDATA=str(path / "Roaming"),
        AU_ALLOW_MULTIPLE_PROCESSES="1",
        AU_QT_QPA_PLATFORM="offscreen",
        QT_QPA_PLATFORM="offscreen",
        QT_QUICK_BACKEND="software",
        TEMP=str(path),
        TMP=str(path),
    )
    if plugins:
        env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins)
    show = subprocess.STARTUPINFO()
    show.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    show.wShowWindow = 0
    opts = dict(startupinfo=show, creationflags=subprocess.CREATE_NO_WINDOW)
    script = case or src / "tests/hold.js"
    if reopen_test:
        # Stock Testflow starts empty even with a positional project. Use
        # Audatown's project/open action after the test desktop is ready.
        script = path / "open-test.js"
        script.write_text(
            'function main() {\n'
            '    api.testflow.runTestCase({name: "Reopen", description: "Private AUP4", steps: [\n'
            '        {name: "Open the saved project", func: function () {\n'
            '            api.dispatcher.dispatch("command://project/open?url=" + '
            + json.dumps(file.as_uri()) + ')\n'
            '        }},\n'
            '        {name: "Serve the external clients", func: function () { api.testflow.sleep(1800000) }}\n'
            '    ]})\n'
            '}\n', encoding="utf-8")
    dst = path / "session.ac"
    with (path / "runtime.log").open("wb") as log:
        opts.update(stdout=log, stderr=log)
        proc, session = audioctl.launch(
            editor,
            access,
            dst,
            media=None if reopen_test else file,
            profile=path / "profile",
            child_args=("--debug", "--test-case", script),
            extra_env=env,
            options=opts,
        )
        try:
            end = time.monotonic() + 60
            while time.monotonic() < end:
                result = ac.data(session, "session.get")
                if (empty and result["projectId"] is None) or result["durationNs"] == "45000000000":
                    break
                time.sleep(0.15)
            else:
                raise TimeoutError("The test file did not finish loading")
            assert result["grants"][0] == "read"
            (path / "ready").write_text("OK", encoding="ascii")
            print("Ready", proc.pid, access, hz, flush=True)
            while not (path / "finish").exists() and proc.poll() is None:
                time.sleep(0.15)
        finally:
            # Testflow uses _Exit on its way out. Production shutdown is
            # covered independently by the quiesce/release ABI tests.
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=15)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("editor", type=Path)
    p.add_argument("tmp", type=Path)
    p.add_argument("--plugins", type=Path)
    p.add_argument("--case", type=Path)
    p.add_argument("--reopen-test", action="store_true", help="Reopen the private test project read-only")
    p.add_argument("--access", choices=["read", "transport", "edit", "audio"], default="transport")
    p.add_argument("--hz", type=int, choices=[44100, 48000, 96000], default=48000)
    p.add_argument("--channels", type=int, choices=[1, 2], default=1)
    p.add_argument("--empty", action="store_true")
    args = p.parse_args()
    start(
        args.editor.resolve(),
        args.tmp.absolute(),
        args.plugins.resolve() if args.plugins else None,
        args.access,
        args.hz,
        args.case.resolve() if args.case else None,
        args.reopen_test,
        args.channels,
        args.empty,
    )
