# SPDX-License-Identifier: GPL-3.0-only
"""Windows UTF-8 regression. Run only on a fresh directory, with the path fixes applied."""

import argparse
from pathlib import Path
import json
import subprocess
import sys
import time
import tomllib

src = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(src / "clients"))
import acwire as ac


def run(app, folder, plugins, count):
    folder.mkdir(parents=True)
    cli = app / "AudioControlAPI.exe"
    editor = app / "bin/Audatown4.exe"
    results = []
    for i in range(count):
        d = folder / f"Sesión portátil · número {i + 1:02d}"
        private = d / "session.ac"
        run = [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            src / "tests/editor_fixture.py",
            editor,
            d,
            "--plugins",
            plugins,
            "--access",
            "read",
            "--hz",
            "48000",
        ]
        p = subprocess.Popen(run)
        try:
            end = time.monotonic() + 80
            while not (d / "ready").is_file() and p.poll() is None and time.monotonic() < end:
                time.sleep(0.1)
            if not (d / "ready").is_file():
                raise RuntimeError(f"No se cargó el proyecto de prueba {i + 1}.")
            session = ac.load_session(private)
            current = ac.data(session, "session.get")
            assert current["durationNs"] == "45000000000" and current["grants"] == ["read"]
            with ac.open_clock(d / "session.ac.clock") as clock:
                assert clock.sample()["state"] == "stopped"
            text = subprocess.check_output([cli, "--session", private, "config"], timeout=10).decode(
                "utf-8"
            )
            body, toml = text.replace("\r\n", "\n").split("\n\n")
            one = json.loads(body)["mcpServers"]["audatown"]
            two = tomllib.loads(toml)["mcp_servers"]["audatown"]
            assert one == two and Path(one["command"]).samefile(cli)
            assert one["args"] == ["--session", str(private), "mcp"]
            logdir = d / "profile/AppData/logs"
            assert any(f.stat().st_size > 0 for f in logdir.glob("*.log"))
            assert "failed open log file" not in (d / "runtime.log").read_text(
                encoding="utf-8", errors="replace"
            )
            results.append(
                {
                    "index": i + 1,
                    "wavDurationNs": current["durationNs"],
                    "clock": "stopped",
                    "mcpConfig": "ok",
                    "log": "ok",
                }
            )
        finally:
            if d.exists() and p.poll() is None:
                (d / "finish").touch()
            p.wait(timeout=20)
        (folder / "report.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print("Unicode paths OK", len(results))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("app", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--plugins", type=Path, required=True)
    p.add_argument("--count", type=int, choices=range(1, 51), default=6)
    a = p.parse_args()
    run(a.app.absolute(), a.folder.absolute(), a.plugins.absolute(), a.count)
