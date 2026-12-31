# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import sys, time, json, subprocess, hashlib

import argparse

src = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(src / "clients"))
import acwire as ac
import audioctl as c

parser = argparse.ArgumentParser(description="Run the release tests with an isolated, silent test project.")
parser.add_argument("app", type=Path, help="Portable AudioControl folder")
parser.add_argument("folder", type=Path, help="A new test directory")
parser.add_argument(
    "--plugins", type=Path, required=True, help="Qt platforms folder containing qoffscreen.dll"
)
parser.add_argument("--schemas", type=Path, help="Optional MCP schema files")
args = parser.parse_args()
app = args.app.absolute()
w = args.folder.absolute()
w.mkdir(parents=True)
platform = args.plugins.absolute()
assert (platform / "qoffscreen.dll").exists()
editor = app / "bin/Audatown4.exe"
client = app / "AudioControlAPI.exe"
probe = app / "AudioClockProbe.exe"


def script(name, *args):
    return [sys.executable, "-I", "-B", "-X", "utf8", src / "tests" / name, *args]


def sub(args):
    p = subprocess.run(args, capture_output=True, timeout=120)
    if p.returncode:
        print(
            p.stdout.decode("utf-8", "replace")[:1000],
            p.stderr.decode("utf-8", "replace")[:800],
            flush=True,
        )
        raise RuntimeError(args)
    return json.loads(p.stdout)


def test(hz, access):
    d = w / (str(hz) + access)
    if d.exists():
        raise FileExistsError(d)
    f = d / "session.ac"
    cmd = script("editor_fixture.py", editor, d, "--plugins", platform, "--access", access, "--hz", str(hz))
    p = subprocess.Popen(cmd)
    try:
        until = time.monotonic() + 195
        while not (d / "ready").is_file() and p.poll() is None and time.monotonic() < until:
            time.sleep(0.12)
        assert (d / "ready").is_file()
        s = ac.load_session(f)
        summary = {
            "access": access,
            "project": hz,
            "editorSHA256": hashlib.sha256(editor.read_bytes()).hexdigest(),
        }
        summary["contract"] = sub(
            script("contract.py", d, client, *([args.schemas.absolute()] if args.schemas else []))
        )
        extra = ["--silent-test-only"] if access != "read" else []
        if "control" in summary["contract"]["services"]:
            extra.append("--unbound-mix")
        summary["mcp"] = sub(script("mcp_sdk.py", client, f, *extra))
        summary["clockCli"] = sub(
            [client, "--session", d / "session.ac.clock", "clock", "--seconds", "0.001", "--hz", "250"]
        )
        assert summary["clockCli"]["state"] == "stopped"
        print("Contract", summary["contract"], "MCP", len(summary["mcp"]["called"]), flush=True)
        if access != "read":
            summary["timing"] = sub(script("benchmark.py", d, "240", "8"))
            print(
                "Playback",
                summary["timing"]["continuous"]["states"],
                summary["timing"]["continuous"]["clock_read_us"],
                flush=True,
            )
            assert (
                c.observe(s, ac.invoke(s, "transport.seek", dict(targetNs="6250000000", mode="play")))[
                    "data"
                ]["status"]
                == "observed"
            )
            time.sleep(0.5)
            summary["native"] = sub([probe, d / "session.ac.clock", "100000"])
            print("Native", summary["native"], flush=True)
            (d / "native.json").write_text(json.dumps(summary["native"], indent=2), encoding="utf-8")
            assert c.observe(s, ac.invoke(s, "transport.stop"))["data"]["status"] == "observed"
            assert summary["native"]["covered"] > 90000, summary["native"]
            assert summary["timing"]["projectHz"] == hz and summary["timing"]["dropped"] == "0"
        (d / "report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary
    finally:
        if p.poll() is None and d.exists():
            (d / "finish").touch()
        status = p.wait(timeout=25)
        if status and sys.exc_info()[0] is None:
            raise RuntimeError(f"Editor fixture exited with status {status}")


results = []
for hz, a in [(48000, "transport"), (44100, "edit"), (96000, "transport"), (48000, "read")]:
    results.append(test(hz, a))
    (w / "report.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
print("All complete")
