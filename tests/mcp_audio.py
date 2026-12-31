# SPDX-License-Identifier: GPL-3.0-only
"""Exercise all eight optional audio tools with the official SDK and a synthetic project."""
import argparse
import asyncio
import json
import secrets
import sys
from pathlib import Path

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]
from audatown import Audatown
from audatown.audio import AudioBlock
from isolated import editor


async def run(binary, path, enabled):
    host = Audatown(path, timeout=15)
    command = [str(binary)] if binary.suffix == ".exe" else [sys.executable, "-B", str(binary)]
    command.extend(["--session", str(path), "mcp", "--allow-audio", "--allow-splits"])
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with stdio_client(params) as (read, send), ClientSession(read, send) as client:
        await client.initialize()
        tools = await client.list_tools()
        names = {t.name for t in tools.tools}
        if not enabled:
            assert len(names) == 21 and "audatown_apply_edit" not in names
            return
        assert len(names) == 29, names

        async def call(tool, expect=None, **args):
            response = await client.call_tool("audatown_" + tool, arguments=args)
            body = response.structuredContent
            raw = response.content[0].text
            assert body and body == json.loads(raw)
            assert all(text not in raw for text in ("AudioControl-PCM-", "mapping", "session.ac", str(path.parent)))
            if expect:
                assert response.isError and body["error"]["code"] == expect, (tool, body)
                return body["error"]
            assert not response.isError, (tool, body)
            return body["data"]

        audio = host.audio()
        state = audio.snapshot()
        track = state["tracks"][0]
        scope = audio.scope
        ident = dict(trackId=track["id"], key=track["key"])
        with audio.transaction(state) as tx:
            signal = AudioBlock(48000, np.random.default_rng(42).uniform(-0.2, 0.2, 48000))
            tx.replace(track["id"], 0, signal)
            tx.replace(track["id"], 48000, signal.shift(245).gain(-6))
            audio.apply(tx.preview())
        revision = (await call("session_get"))["revision"]
        mix = await call("mix_get", **scope)
        item = mix["tracks"][0]
        assert item["trackId"] == track["id"] and item["key"] == track["key"]
        assert item["sampleRate"] == 48000 and item["channels"] == 1
        assert item["startFrame"] == "0" and int(item["endFrame"]) == 45 * item["sampleRate"]
        guard = {**scope, "expectedRevision": revision}
        span = {**ident, "startFrame": "0", "endFrame": "48000"}
        other = dict(sourceTrackId=track["id"], sourceKey=track["key"], sourceStartFrame="48000")
        args = {**guard, **span}
        analysis = await call("analyze_audio", **args)
        assert analysis["frames"] == 48000 and -20 < analysis["lufs"] < -10
        assert "candidates" in await call("detect_dialogue", **args)
        pair = {**args, **other}
        compared = await call("compare_tracks", **pair, maxLagFrames=2048)
        assert compared["lagFrames"] == 245
        aligned = await call("align_audio", **pair, maxLagFrames=2048)
        assert aligned["reliable"] and aligned["shiftFrames"] == -245
        matched = await call("match_loudness", **pair)
        assert abs(matched["gainDb"] - 6) < 0.2
        await call("preview_edit", "BAD_REQUEST", **guard, requestKey=secrets.token_hex(16),
                   edits=[dict(**span, kind="gain", gainDb=9, path="bad")])
        await call("analyze_audio", "STALE_TRACK", **{**args, "key": "1" * 32})
        plan = await call("preview_edit", **guard, requestKey=secrets.token_hex(16), edits=[
            dict(kind="replaceDialogue", **span, **other, crossfadeFrames=240, shiftFrames=-245),
            dict(kind="gain", **ident, startFrame="48000", endFrame="96000", gainDb=-4)])
        assert len(plan["edits"]) == 2 and plan["undoSteps"] == 1
        np.testing.assert_array_equal(audio.read_samples(track["id"], 0, 48000).data, signal.data)
        pending = {**guard, "planId": plan["planId"]}
        await call("apply_edit", "CONFIRMATION_REQUIRED", **pending, confirmed=False, requestKey=secrets.token_hex(16))
        changed = await call("apply_edit", **pending, confirmed=True, requestKey=secrets.token_hex(16))
        assert changed["status"] == "applied"
        await call("apply_edit", "STALE_REVISION", **pending, confirmed=True, requestKey=secrets.token_hex(16))
        assert not np.array_equal(audio.read_samples(track["id"], 0, 48000).data, signal.data)
        undone = await call("undo_edit", **scope, expectedRevision=changed["revision"], planId=plan["planId"],
                            confirmed=True, requestKey=secrets.token_hex(16))
        assert undone["status"] == "undone"
        np.testing.assert_array_equal(audio.read_samples(track["id"], 0, 48000).data, signal.data)
        print("Official MCP SDK. 29 tools, 8 PCM calls, 245-frame lag, loudness, approval, stale plan, undo passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--plugins", type=Path, required=True)
    opt = parser.parse_args()
    opt.folder.mkdir(parents=True)
    for level in ("audio", "edit"):
        with editor(opt.app, opt.folder / level, opt.plugins, level) as session:
            asyncio.run(run(opt.app / "AudioControlAPI.exe", session, level == "audio"))
