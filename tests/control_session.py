# SPDX-License-Identifier: GPL-3.0-only
"""Integration checks. Called only by run_extension.py on its disposable project."""

from __future__ import annotations

import asyncio
import secrets
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "python"))
from audatown import Audatown, AudatownError


def check_error(code, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except AudatownError as exc:
        assert exc.code == code, (code, exc.code)
    else:
        raise AssertionError(f"Expected {code}")


def check_session(app, descriptor, access):
    controls = Audatown(descriptor).controls()
    state = controls.snapshot()
    track = state["tracks"][0]
    assert (
        state["detail"] and len(state["tracks"]) == 1 and int(track["end"]) == 2160000
    )
    assert "snapshot" in controls.allowed and "applySplit" in controls.methods
    assert ("viewport" in controls.allowed) == (access != "read")
    asyncio.run(check_split_gate(app / "AudioControlAPI.exe", descriptor, access))
    if access != "edit":
        assert "previewSplit" not in controls.allowed
        check_error("FORBIDDEN", controls.bind, state, track["id"])
        return
    assert controls.allowed == controls.methods
    # Binding without a color must leave the existing palette entry intact.
    identity = controls.bind(state, track["id"])
    key = identity["key"]
    assert key and identity["color"] == track["color"]
    check_error("STALE_REVISION", controls.bind, state, track["id"])
    live = controls.snapshot()
    assert controls.resolve(live, key)["id"] == track["id"]
    controls.set_color(live, key, "#12C984")
    current = controls.snapshot()
    assert controls.resolve(current, key)["color"] == "#12C984"
    check_error("RANGE", controls.preview_split, current, key, [2160000])
    old = controls.preview_split(current, key, [48000])
    preview = controls.preview_split(current, key, [48000, 96000, 216000])
    check_error("STALE_PLAN", controls.apply_split, old)
    assert preview["clipsBefore"] == 1 and preview["clipsAfter"] == 4
    assert preview["durationFrames"] == "2160000"
    assert len(controls.snapshot()["tracks"][0]["clips"]) == 1
    applied = controls.apply_split(preview)
    result = controls.snapshot()
    assert result["revision"] == applied["revision"]
    assert int(result["history"]) == int(current["history"]) + 1
    after = controls.resolve(result, key)
    assert [int(c["start"]) for c in after["clips"]] == [0, 48000, 96000, 216000]
    assert after["start"] == track["start"] and after["end"] == track["end"]
    check_error("STALE_REVISION", controls.apply_split, preview)
    check_error("RANGE", controls.preview_split, result, key, [48000])
    undo = controls.undo_split(applied)
    assert undo["undone"] and undo["clips"] == 1
    restored = controls.snapshot()
    assert restored["history"] == current["history"]
    assert (
        controls.resolve(restored, key)["clips"]
        == controls.resolve(current, key)["clips"]
    )
    check_error("STALE_REVISION", controls.undo_split, applied)
    print(
        "Python track identity, color, preview, split, undo and stale guards passed",
        flush=True,
    )
    asyncio.run(mcp_split(app / "AudioControlAPI.exe", descriptor))
    assert len(controls.snapshot()["tracks"][0]["clips"]) == 1


async def check_split_gate(binary, descriptor, access):
    """Non-editing access or a missing client opt-in must keep edits unavailable."""
    args = ["--session", str(descriptor), "mcp"]
    if access != "edit":
        args.append("--allow-splits")
    params = StdioServerParameters(command=str(binary), args=args)
    async with (
        stdio_client(params) as (read, send),
        ClientSession(read, send) as client,
    ):
        await client.initialize()
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert len(names) == 18
        for action in ("preview", "apply", "undo"):
            method = "audatown_split_" + action
            assert method not in names
            try:
                await client.call_tool(method, arguments={})
            except McpError as exc:
                assert exc.error.code == -32602 and exc.error.message == "Unknown tool"
            else:
                raise AssertionError(f"Unadvertised tool reached the handler: {method}")
    print("MCP split opt-in gate verified for", access, flush=True)


async def mcp_split(binary, descriptor):
    params = StdioServerParameters(
        command=str(binary),
        args=["--session", str(descriptor), "mcp", "--allow-splits"],
    )
    async with (
        stdio_client(params) as (read, send),
        ClientSession(read, send) as client,
    ):
        await client.initialize()
        tools = await client.list_tools()
        assert len(tools.tools) == 21

        async def call(name, **args):
            response = await client.call_tool("audatown_" + name, arguments=args)
            body = response.structuredContent
            assert not response.isError and body["ok"], (name, body)
            return body["data"]

        session = await call("session_get")
        ctx = {k: session[k] for k in ("sessionId", "projectId")}
        mix = await call("mix_get", **ctx)
        track = mix["tracks"][0]
        preview = await call(
            "split_preview",
            **ctx,
            expectedRevision=mix["revision"],
            requestKey=secrets.token_hex(16),
            trackId=track["trackId"],
            key=track["key"],
            frames=["48000", "144000"],
        )
        assert preview["clipsAfter"] == 3
        applied = await call(
            "split_apply",
            **ctx,
            expectedRevision=preview["revision"],
            requestKey=secrets.token_hex(16),
            planId=preview["planId"],
        )
        assert not applied["undone"] and applied["clips"] == 3
        undo = await call(
            "split_undo",
            **ctx,
            expectedRevision=applied["revision"],
            requestKey=secrets.token_hex(16),
            planId=applied["planId"],
        )
        assert undo["clips"] == 1 and undo["undone"]
        print(
            "21 MCP tools with --allow-splits. Preview, apply and targeted undo passed",
            flush=True,
        )


def check_caf(descriptor, folder):
    controls = Audatown(descriptor).controls()
    original = folder / "channels.caf"
    state = controls.snapshot()
    rows = {r["name"]: r for r in state["tracks"]}
    layout = [
        {"key": rows[name]["key"], "color": rows[name]["color"], "label": name}
        if name
        else None
        for name in ("LFE", None, "ID 10")
    ]
    job = controls.render_caf(
        state, original, layout, rate=48000, frames=48000, output=folder
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        status = controls.job(job["job"])
        if status["status"] != "running":
            assert status["status"] == "done", status["error"]
            assert Path(job["output"]).read_bytes() == original.read_bytes()
            print(
                "Generic CAF render verified byte for byte with monitoring ignored",
                flush=True,
            )
            return
        time.sleep(0.04)
    raise TimeoutError("Generic render")
