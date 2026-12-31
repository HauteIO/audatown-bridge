# SPDX-License-Identifier: GPL-3.0-only
"""Test direct editor startup on a private copy without a viewer or a launcher."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

SDK = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(SDK / "tests"))
sys.path.insert(0, str(SDK / "clients"))
import acwire as ac
from warmup import prepare_plugins


def prepare(folder, plugins, rate=48000, mode=None, *, legacy_only=False):
    folder.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("AUDIOCONTROL_")}
    env.update(
        LOCALAPPDATA=str(folder),
        APPDATA=str(folder / "Roaming"),
        AU_ALLOW_MULTIPLE_PROCESSES="1",
        QT_QPA_PLATFORM="offscreen",
        AU_QT_QPA_PLATFORM="offscreen",
        QT_QPA_PLATFORM_PLUGIN_PATH=str(plugins),
        QT_QUICK_BACKEND="software",
        TEMP=str(folder),
        TMP=str(folder),
    )
    base = folder / "AudatownAudioControl"
    settings = base / "Perfil/AppData/Audatown/Audatown4AudioControl.ini"
    settings.parent.mkdir(parents=True)
    text = f"[SamplingRate]\nDefaultProjectSampleRate={rate}\n"
    if mode is not None:
        text += f"\n[AudioControl]\nStartup={mode}\n"
        if not legacy_only:
            text += f"ExtendedStartup={mode}\n"
    settings.write_text(text, encoding="utf-8")
    audio = folder / "Prueba reloj · sesión á.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", "uncompressed"))
        for _ in range(45):
            stream.writeframesraw(bytes(2 * rate))
    return env, base / "sesion.ac", audio


def check(app, folder, plugins, name, mode, grants, *, write=False, script=None,
          normal=False, legacy_only=False, compiled_out=False):
    d = folder / name
    env, session_path, audio = prepare(d, plugins, mode=mode, legacy_only=legacy_only)
    clock_path = session_path.with_name("sesion.ac.clock")
    assert session_path.absolute() != ac.DEFAULT.absolute() and not session_path.exists()
    cli = app / "AudioControlAPI.exe"
    editor = app / "bin/Audatown4.exe"
    cmd = [editor]
    if not compiled_out:
        # The stock Testflow runner creates its own temporary user directory.
        # Only the optional host understands the private profile for warmup.
        prepare_plugins(editor, d, d / "AudatownAudioControl/Perfil", plugins)
        cmd.extend(["--import-media-file", audio])
    if not normal:
        cmd.extend(["--debug", "--test-case", script or SDK / "tests/hold.js"])
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0

    def invoke(args, ok=True, deadline=25):
        result = subprocess.run(
            args,
            check=False,
            cwd=d,
            capture_output=True,
            env=env,
            timeout=deadline,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if (result.returncode == 0) != ok:
            raise RuntimeError(
                f"{name} · {args[0]} · {result.returncode} · {result.stderr[:220]!r} · {result.stdout[:240]!r}"
            )
        return json.loads(result.stdout)

    report = {"case": name, "viewer": False, "active": False}
    log = d / "runtime.log"
    with log.open("wb") as stream:
        proc = subprocess.Popen(
            cmd,
            env=env,
            cwd=editor.parent,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=stream,
            startupinfo=startup,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            end = time.monotonic() + 70
            while proc.poll() is None and time.monotonic() < end:
                if session_path.exists():
                    break
                if not grants and b"[testflow] running script" in log.read_bytes():
                    time.sleep(1)
                    break
                time.sleep(0.1)
            assert proc.poll() is None, (name, proc.returncode)
            if not grants:
                assert b"[testflow] running script" in log.read_bytes(), name
                assert not session_path.exists() and not clock_path.exists(), name
                assert not invoke([cli, "session"], ok=False)["ok"]
                return report
            if not session_path.exists():
                raise RuntimeError(f"{name} did not publish its private descriptor")
            handle = ac.load_session(session_path)
            assert handle["pid"] == proc.pid
            end = time.monotonic() + 45
            while proc.poll() is None and time.monotonic() < end:
                current = ac.data(handle, "session.get")
                if current["durationNs"] == "45000000000":
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"{name} did not load the silent test file")
            assert current["grants"] == grants, (name, current["grants"])
            assert current["sessionId"] == handle["sessionId"]
            # Verify default discovery before *any* operation that changes the test project.
            assert invoke([cli, "session"])["data"]["sessionId"] == handle["sessionId"]
            with ac.open_clock(clock_path) as clock:
                assert clock.sample()["state"] == "stopped"
            report.update(active=True, grants=grants, clock="stopped", durationNs=current["durationNs"])
            scope = {k: current[k] for k in ("sessionId", "projectId")}
            services = ac.data(handle, "bridge.capabilities", {"sessionId": current["sessionId"]})["services"]
            report["services"] = services
            if "audio" in services:
                assert services.get("control") == 1 and services.get("timeline") == 1
            if "control" in services:
                selected = ac.data(handle, "control.capabilities", scope)
                expected = {"snapshot"}
                if "transport" in grants:
                    expected.add("viewport")
                if mode in (3, 4):
                    expected = set(selected["methods"])
                assert set(selected["allowed"]) == expected
                assert set(selected["methods"]) >= {
                    "snapshot", "viewport", "bind", "color", "mix", "import", "render", "job",
                    "cancel", "save", "previewSplit", "applySplit", "undoSplit",
                }
            if "timeline" in services:
                page = ac.data(handle, "timeline.events", scope)
                assert page["reset"] and page["cursor"] == page["head"] and not page["items"]
            if "audio" in services:
                pcm = ac.data(handle, "audio.capabilities", scope)
                assert set(pcm["methods"]) >= {"read", "allocate", "release", "preview", "discard", "apply", "undo"}
                assert set(pcm["edits"]) >= {"replace", "moveClip", "mix", "duplicateTrack"}
                assert pcm["allowed"] == (pcm["methods"] if mode == 4 else [])
                report["pcm"] = bool(pcm["allowed"])
            if write:
                assert invoke([cli, "tracks"])["data"]["items"][0]["name"].startswith("Prueba reloj")
                cmd = [
                    sys.executable,
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    SDK / "tests/mcp_sdk.py",
                    cli,
                    session_path,
                    "--silent-test-only",
                ]
                if "control" in services:
                    cmd.append("--unbound-mix")
                reply = invoke(cmd, deadline=95)
                assert len(reply["called"]) == (18 if "control" in services else 16)
                report["mcpToolsCalled"] = len(reply["called"])
                explicit = [cli, "--session", session_path]
                assert invoke([*explicit, "seek", "12.5"])["data"]["status"] == "observed"
                assert invoke([*explicit, "transport"])["data"]["positionNs"] == "12500000000"
                assert not invoke([*explicit, "launch", "--access", "edit"], ok=False)["ok"]
                assert ac.load_session(session_path)["pid"] == proc.pid
                report.update(cliSeekSeconds=12.5, refusedRelaunch=True)
            elif grants == ["read"]:
                result = invoke([cli, "--session", session_path, "seek", "5"], ok=False)
                assert result["error"]["code"] == "FORBIDDEN", result
                report["refusedSeek"] = True
            return report
        finally:
            # Offscreen Testflow fixtures do not use the normal interactive shutdown sequence.
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=15)


def main():
    if not __debug__:
        raise RuntimeError("Run without Python optimization flags.")
    parser = argparse.ArgumentParser()
    parser.add_argument("app", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--plugins", type=Path, required=True)
    parser.add_argument("--expect-disabled", action="store_true",
                        help="Check a separately staged editor compiled without the optional host.")
    args = parser.parse_args()
    folder = args.folder.absolute()
    folder.mkdir(parents=True)
    app = folder / "Aplicación portátil"
    plugins = args.plugins.resolve()
    assert (plugins / "qoffscreen.dll").exists()
    shutil.copytree(args.app.resolve(), app, ignore=shutil.ignore_patterns("Visor3D"))
    assert not (app / "Visor3D").exists() and not (app / "AudioControl.exe").exists()
    assert not any((app / "_internal").glob("*tk*"))
    manifest = app / "bin/AudioControl.json"
    initial = manifest.read_bytes()
    config = json.loads(initial)
    # Override only the isolated copy. A real package can default to off, read or transport.
    config["defaultAccess"] = "transport"
    manifest.write_text(json.dumps(config), encoding="utf-8")
    reports = []

    def run(*params, **kw):
        report = check(app, folder, plugins, *params, **kw)
        print(json.dumps(report), flush=True)
        reports.append(report)
        (folder / "report.json").write_text(json.dumps(reports, indent=2), encoding="utf-8")

    transport = ["read", "transport", "selection"]
    try:
        if args.expect_disabled:
            # Valid DLL and manifest, with a permissive preference in the test
            # profile. None can start the bridge in a stock build.
            assert config["format"] == 1 and config["defaultAccess"] == "transport"
            dll = app / "bin/AudioControlBridge.dll"
            assert hashlib.sha256(dll.read_bytes()).hexdigest() == config["bridgeSha256"]
            run("compiled-off", 4, [], compiled_out=True)
            return
        run("default", None, transport, write=True)
        run("disabled", 0, [])
        run("read", 1, ["read"])
        run("transport", 2, transport)
        run("edit", 3, [*transport, "rename"])
        if "audio" in reports[0]["services"]:
            run("audio", 4, [*transport, "rename"])
        if "control" in reports[0]["services"]:
            # A preference saved by the old rename-only editor must not
            # authorize file transfers in a newer host.
            config["defaultAccess"] = "off"
            manifest.write_text(json.dumps(config), encoding="utf-8")
            run("legacy-edit", 3, [], legacy_only=True)
        run("invalid", 777, [])
        config["defaultAccess"] = "edit"
        manifest.write_text(json.dumps(config), encoding="utf-8")
        run("reject-packaged-edit", None, [])
        config["defaultAccess"] = "audio"
        manifest.write_text(json.dumps(config), encoding="utf-8")
        run("reject-packaged-audio", None, [])
        config["bridgeSha256"] = "0" * 64
        manifest.write_text(json.dumps(config), encoding="utf-8")
        run("reject-wrong-dll", 2, [])
    finally:
        manifest.write_bytes(initial)


if __name__ == "__main__":
    main()
