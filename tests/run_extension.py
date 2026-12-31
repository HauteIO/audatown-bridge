# SPDX-License-Identifier: GPL-3.0-only
"""Verify the additional host services with synthetic media in new test profiles."""

import argparse
import ctypes
import json
import re
import secrets
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
TESTS = ROOT / "tests"
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(ROOT / "clients"))
import acwire as ac
from control_session import check_session, check_caf


def _read_view(view, snapshot):
    """Read an existing mapping. No named object is created by the test."""
    token = view["map"]
    assert re.fullmatch("[0-9a-f]{32}", token)
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    ptr = ctypes.c_void_p
    u32 = ctypes.c_uint32
    api.OpenFileMappingW.argtypes = [u32, ctypes.c_int, ctypes.c_wchar_p]
    api.OpenFileMappingW.restype = ptr
    api.MapViewOfFile.argtypes = [ptr, u32, u32, u32, ctypes.c_size_t]
    api.MapViewOfFile.restype = ptr
    api.UnmapViewOfFile.argtypes = [ptr]
    api.CloseHandle.argtypes = [ptr]
    handle = api.OpenFileMappingW(4, False, "Local\\Meta3D-View-" + token)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        data = api.MapViewOfFile(handle, 4, 0, 0, 64)
        if not data:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            for _ in range(50):
                seq = ctypes.c_uint64.from_address(data).value
                raw = ctypes.string_at(data, 64)
                if seq and not seq % 2 and seq == ctypes.c_uint64.from_address(data).value:
                    n, magic, sid, pid, begin, span, flags, _ = struct.unpack("<QQQQddQQ", raw)
                    assert n == seq and magic == 0x4D33565400010001
                    assert str(sid) == snapshot["sessionId"] and str(pid) == snapshot["projectId"]
                    assert abs(begin - view["start"]) < 1e-6 and abs(span - view["span"]) < 1e-6
                    assert flags & 1 == int(view["pinned"]) and bool(flags & 2) == view["follow"]
                    return
                time.sleep(0.002)
            raise TimeoutError("No stable timeline view")
        finally:
            api.UnmapViewOfFile(data)
    finally:
        api.CloseHandle(handle)


def _media(folder, invoke, snapshot):
    """Three physical slots, including one silent bed channel."""
    frames = 48000
    caf = folder / "channels.caf"
    header = struct.pack(">4sHH4sQd4sIIIII4sQI", b"caff", 1, 0, b"desc", 32, 48000.0,
                         b"lpcm", 0, 9, 1, 3, 24, b"data", frames * 9 + 4, 0)
    frame = bytes.fromhex("010000 000000 fe0000")
    with caf.open("xb") as dst:
        dst.write(header + frame * frames)
    layout = [dict(label="LFE", color="#458DCB"), None, dict(label="ID 10", color="#CA822B")]

    def run(method, order, reject=None, expected="done"):
        key = secrets.token_hex(16)
        details = dict(expectedRevision=snapshot()["revision"], requestKey=key, layout=order,
                       frames=str(frames), rate=48000, caf=str(caf))
        target = folder / (".meta3d-" + key)
        if method == "meta.render":
            target.mkdir()
            details["folder"] = str(target)
        invoke(method, reject=reject, **details)
        if reject:
            assert not (target / "render.audio").exists()
            return
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            j = invoke("meta.job", job=key)
            if j["status"] != "running":
                assert j["status"] == expected, j.get("status")
                if expected == "failed":
                    assert j.get("error") and not (target / "render.audio").exists()
                return target
            time.sleep(0.04)
        raise TimeoutError(method)

    # A null slot is legal only for verified digital silence.
    run("meta.import", [None, None, layout[2]], expected="failed")
    assert len(snapshot()["tracks"]) == 1
    run("meta.import", layout)
    loaded = snapshot()
    by_name = {t["name"]: t for t in loaded["tracks"]}
    assert len(loaded["tracks"]) == 3 and {"LFE", "ID 10"}.issubset(by_name)
    assert by_name["LFE"]["key"] != by_name["ID 10"]["key"]
    for row in layout:
        if row is not None:
            t = by_name[row["label"]]
            assert t["key"] and t["mono"] and t["rate"] == 48000 and int(t["end"]) == frames
            row.update(trackId=t["id"], key=t["key"])
    # The original 45-second test track cannot replace a 1-second object.
    long_track = next(t for t in loaded["tracks"] if t["name"].startswith("Prueba reloj"))
    wrong = dict(layout[2], trackId=long_track["id"], key=long_track["key"])
    run("meta.render", [layout[0], None, wrong], reject="DURATION")
    run("meta.render", [None, None, layout[2]], expected="failed")
    # Monitoring controls must not change exported PCM.
    def monitor(row, control, value):
        state = invoke("meta.mix", expectedRevision=snapshot()["revision"],
                       requestKey=secrets.token_hex(16), trackId=row["trackId"],
                       key=row["key"], control=control, value=value)
        assert state[control] == value
    monitor(layout[0], "mute", True)
    monitor(layout[2], "solo", True)
    rendered = run("meta.render", layout) / "render.audio"
    assert rendered.read_bytes() == caf.read_bytes(), "Unexpected CAF round trip"
    check_caf(folder / "session.ac", folder)
    monitor(layout[2], "solo", False)
    monitor(layout[0], "mute", False)
    project = folder / "Edición de prueba.aup4"
    assert not project.exists()
    invoke("meta.save", path=str(project), requestKey=secrets.token_hex(16),
           expectedRevision=snapshot()["revision"])
    assert project.is_file() and project.stat().st_size > 0
    return {t["name"]: (t["key"], t["color"], t["end"]) for t in snapshot()["tracks"]}


def run_case(app, temp, plugins, access, saved=None):
    folder = temp / ("reopen" if saved else access)
    descriptor = folder / "session.ac"
    assert not folder.exists() and descriptor != ac.DEFAULT
    python = [sys.executable, "-I", "-B", "-X", "utf8"]
    cmd = python + [TESTS / "editor_fixture.py", app / "bin/Audatown4.exe", folder,
                    "--plugins", plugins, "--access", access, "--hz", "48000"]
    if saved:
        cmd.append("--reopen-test")
    proc = subprocess.Popen(cmd)
    try:
        deadline = time.monotonic() + 195
        while not (folder / "ready").is_file() and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.15)
        assert (folder / "ready").is_file()
        handle = ac.load_session(descriptor)
        before = ac.data(handle, "session.get")
        assert before["durationNs"] == "45000000000"
        ctx = {key: before[key] for key in ("sessionId", "projectId")}

        def invoke(method, reject=None, **args):
            reply = ac.request(handle, method, dict(**ctx, **args), timeout=15)
            if reject:
                assert not reply["ok"] and reply["error"]["code"] == reject, method
                return None
            assert reply["ok"], (method, reply.get("error", {}).get("code"))
            return reply["data"]

        def snapshot():
            return invoke("meta.snapshot", detail=True)

        initial = snapshot()
        if saved:
            actual = {t["name"]: (t["key"], t["color"], t["end"]) for t in initial["tracks"]}
            assert actual == saved and len(actual) == 3
            print("Reopened AUP4. All three track keys, colors and lengths matched", flush=True)
            return
        assert len(initial["tracks"]) == 1 and initial["tracks"][0]["name"].startswith("Prueba reloj")
        t = initial["tracks"][0]
        assert not t["key"] and t["mono"]
        assert initial["edit"] == (access == "edit")
        assert initial["viewport"]["write"] == (access != "read")
        pan = dict(start=2., span=5., expectedRevision=initial["revision"], requestKey=secrets.token_hex(16))
        if access == "read":
            invoke("meta.viewport", reject="FORBIDDEN", **pan)
        else:
            view = invoke("meta.viewport", **pan)
            assert abs(view["start"] - 2.) < 1e-6 and abs(view["span"] - 5.) < 1e-6
            _read_view(view, initial)
            invoke("meta.viewport", reject="KEY_REUSED", **pan)
            stale = dict(pan, requestKey=secrets.token_hex(16), expectedRevision="0")
            invoke("meta.viewport", reject="STALE_REVISION", **stale)
            after = ac.data(handle, "session.get")
            assert before["transport"]["positionNs"] == after["transport"]["positionNs"]
            assert before["revision"] == after["revision"]
        check_session(app, descriptor, access)
        current = snapshot()
        bind = dict(trackId=t["id"], key=current["tracks"][0]["key"], color="#44BB78",
                    expectedRevision=current["revision"], requestKey=secrets.token_hex(16))
        if access != "edit":
            invoke("meta.bind", reject="FORBIDDEN", **bind)
            invoke("meta.save", reject="FORBIDDEN")
        else:
            bound = invoke("meta.bind", **bind)
            assert bound["key"] == snapshot()["tracks"][0]["key"] and bound["key"]
            result = subprocess.run(
                python + [TESTS / "mcp_sdk.py", app / "AudioControlAPI.exe", descriptor,
                          "--silent-test-only", "--with-mix"],
                stdout=subprocess.PIPE, check=True, timeout=90,
            )
            mcp = json.loads(result.stdout)
            assert mcp["tools"] == len(mcp["called"]) == 18
            saved = _media(folder, invoke, snapshot)
            print("18 MCP tools, CAF import, duration, silence, mute/solo, render and save passed", flush=True)
        print(access, "timeline and permissions passed", flush=True)
        return saved
    finally:
        if proc.poll() is None and folder.exists():
            (folder / "finish").touch()
        status = proc.wait(timeout=25)
        if status and sys.exc_info()[0] is None:
            raise RuntimeError(f"Editor fixture exited with status {status}")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run the tests without Python optimization flags")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("app", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--plugins", type=Path, required=True)
    a = p.parse_args()
    assert (a.plugins / "qoffscreen.dll").is_file()
    a.folder.mkdir(parents=True)
    args = a.app.absolute(), a.folder.absolute(), a.plugins.absolute()
    for level in ("read", "transport", "edit"):
        saved = run_case(*args, level)
    assert saved
    run_case(*args, "read", saved)
