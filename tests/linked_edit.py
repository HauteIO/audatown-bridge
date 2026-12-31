# SPDX-License-Identifier: GPL-3.0-only
"""Use MCP to replace one linked cue while a viewer follows the same project."""

import argparse
import asyncio
import json
import secrets
import struct
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]
from audatown import Audatown, Viewer
from audatown.audio import AudioBlock
from isolated import editor
from omniphony_studio import process, studio

RATE = 48000
START = 9 * RATE
END = START + RATE
PAD = 240


def pcm24(samples):
    """Pack exactly representable samples into big-endian signed 24-bit words."""
    words = (samples * 8388608).astype(">i4")
    return words.view(np.uint8).reshape(-1, 4)[:, 1:]


async def verify_render(folder, api, other, target, original, expected):
    # Physical order: a silent slot, object 10, object 11. The donor has
    # a persistent key but no scene binding, so it must never be rendered.
    frames = 45 * RATE
    header = struct.pack(
        ">4sHH4sQd4sIIIII4sQI",
        b"caff",
        1,
        0,
        b"desc",
        32,
        float(RATE),
        b"lpcm",
        0,
        9,
        1,
        3,
        24,
        b"data",
        frames * 9 + 4,
        0,
    )
    source = folder / "channels.caf"
    data = np.zeros((frames, 3, 3), dtype=np.uint8)
    data[:PAD, 1] = pcm24(original[0, :PAD])
    data[START - PAD : END + PAD, 2] = pcm24(original[0])
    with source.open("xb") as stream:
        stream.write(header)
        stream.write(data)
    layout = [
        None,
        {"key": other, "label": "ID 10", "color": "#FF7664"},
        {"key": target, "label": "ID 11", "color": "#405CEA"},
    ]
    job = api.render_caf(api.snapshot(), source, layout, rate=RATE, frames=frames, output=folder)
    async with asyncio.timeout(30):
        while (status := api.job(job["job"]))["status"] == "running":
            await asyncio.sleep(0.04)
    assert status["status"] == "done", status["error"]

    def verify(path):
        with Path(path).open("rb") as stream:
            assert stream.read(len(header)) == header
            assert stream.read() == memoryview(data).cast("B")

    verify(source)
    data[START - PAD : END + PAD, 2] = pcm24(expected[0])
    verify(job["output"])


async def exercise(binary, session, folder, passive):
    host = Audatown(session, timeout=15)
    api, audio = host.controls(), host.audio()
    initial = api.snapshot()
    assert len(initial["tracks"]) == 1 and initial["tracks"][0]["name"].startswith("Prueba reloj")
    target = api.bind(initial, initial["tracks"][0]["id"], color="#405CEA")["key"]

    def duplicate():
        with audio.transaction() as tx:
            return audio.apply(tx.duplicate_track(target).preview())["edits"][0]["newKey"]

    other, donor = duplicate(), duplicate()
    assert len({target, other, donor}) == 3
    rng = np.random.default_rng(42)
    original = AudioBlock(RATE, rng.integers(-(2**20), 2**20, RATE + 2 * PAD) / 8388608)
    replacement = AudioBlock(RATE, rng.integers(-(2**19), 2**19, RATE) / 8388608)
    with audio.transaction() as tx:
        tx.replace(target, START - PAD, original)
        tx.replace(other, 0, AudioBlock(RATE, original.data[:, :PAD]))
        tx.replace(donor, 3 * RATE, replacement)
        audio.apply(tx.preview())
    host.seek(9.25)
    saved = audio.snapshot()

    def identity(state):
        return {r["key"]: (r["id"], r["start"], r["end"], r["rate"], r["color"]) for r in state["tracks"]}

    links = identity(saved)
    assert set(links) == {other, target, donor}
    scene = folder / "channels.json"
    scene.write_text(
        json.dumps(
            {
                "title": "Linked edit",
                "rate": RATE,
                "durationSeconds": 45,
                "objects": [
                    {
                        "id": uid,
                        "label": "ID " + uid,
                        "key": key,
                        "color": color,
                        "keys": [[0, x, 0, 0.5], [45, -x, 0, 0.5]],
                    }
                    for uid, key, color, x in [
                        ("10", other, "#FF7664", -0.5),
                        ("11", target, "#405CEA", 0.5),
                    ]
                ],
            }
        ),
        encoding="utf-8",
    )
    common = [str(binary), "--session", str(session)]
    command = [
        *common,
        "serve",
        "--port",
        "0",
        "--scene",
        str(scene),
        "--require-match",
        "--hz",
        "120",
        "--seconds",
        "75",
        "--follow-stdin",
    ]
    if passive:
        command.extend(["--omniphony-to", passive[0]])
    server = StdioServerParameters(
        command=common[0], args=common[1:] + ["mcp", "--allow-audio", "--allow-splits"]
    )
    with process(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as relay:
        ready = json.loads(await asyncio.wait_for(asyncio.to_thread(relay.stdout.readline), 15))
        assert ready.get("ok") and ready["scene"]["matched"] == 2
        url = ready["url"]
        output = await asyncio.to_thread(
            subprocess.check_output, [*common, "viewer-key", "--port", str(urlsplit(url).port)], timeout=15
        )
        token = json.loads(output)["token"]
        async with (
            Viewer.connect(url, token) as viewer,
            stdio_client(server) as (read, send),
            ClientSession(read, send) as mcp,
        ):
            await viewer.subscribe()
            await mcp.initialize()
            assert len((await mcp.list_tools()).tools) == 29

            async def call(name, **args):
                reply = await mcp.call_tool("audatown_" + name, arguments=args)
                assert not reply.isError, (name, reply.structuredContent)
                return reply.structuredContent["data"]

            async def visible(*ids):
                async with asyncio.timeout(12):
                    while True:
                        frame = await viewer.next_frame()
                        if frame.get("scene") and {r["id"] for r in frame["scene"]["objects"]} == set(ids):
                            assert int(frame["positionNs"]) == 9_250_000_000
                            assert int(frame["scene"]["sample"]) == 444000
                            break
                if passive:
                    await asyncio.to_thread(passive[1], len(ids))

            scope = audio.scope
            info = await call("session_get")
            assert all(info[k] == scope[k] for k in ("sessionId", "projectId"))
            await visible("10", "11")
            api.mix(api.snapshot(), target, "solo", True)
            await visible("11")
            mix = await call("mix_get", **scope)
            cursor = host.timeline_events()["cursor"]
            guard = dict(**scope, expectedRevision=mix["revision"])
            edit = {
                "kind": "replaceDialogue",
                "trackId": links[target][0],
                "key": target,
                "startFrame": str(START),
                "endFrame": str(END),
                "sourceTrackId": links[donor][0],
                "sourceKey": donor,
                "sourceStartFrame": str(3 * RATE),
                "matchLoudness": False,
            }
            plan = await call("preview_edit", **guard, edits=[edit], requestKey=secrets.token_hex(16))
            assert plan["undoSteps"] == 1

            def read_cue():
                return audio.read_samples(target, START - PAD, END + PAD).data

            np.testing.assert_array_equal(read_cue(), original.data)
            # Confirmation here only applies to this isolated synthetic fixture.
            approved = {"planId": plan["planId"], "confirmed": True}
            applied = await call("apply_edit", **guard, **approved, requestKey=secrets.token_hex(16))
            expected = original.data.copy()
            expected[:, PAD:-PAD] = replacement.data
            np.testing.assert_array_equal(read_cue(), expected)
            np.testing.assert_array_equal(
                audio.read_samples(donor, 3 * RATE, 4 * RATE).data, replacement.data
            )
            assert not np.any(audio.read_samples(other, START, END).data)
            assert identity(audio.snapshot()) == links
            events = host.timeline_events(cursor)
            assert any(
                r["type"] == "audio.replaced" and r["data"]["key"] == target for r in events["items"]
            )
            await visible("11")
            await verify_render(folder, api, other, target, original.data, expected)
            print("CAF verified byte for byte with Solo active, silent slot and unchanged ID 10.")
            await call(
                "undo_edit",
                **scope,
                expectedRevision=applied["revision"],
                **approved,
                requestKey=secrets.token_hex(16),
            )
            np.testing.assert_array_equal(read_cue(), original.data)
            assert identity(audio.snapshot()) == links
            api.mix(api.snapshot(), target, "solo", False)
            await visible("10", "11")
        await asyncio.to_thread(relay.communicate, input=b"", timeout=12)
        assert relay.returncode == 0
    print("MCP linked cue, independent donor, sample boundaries, project time, WebSocket and undo passed.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without Python optimization flags.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--plugins", type=Path, required=True)
    parser.add_argument("--studio", type=Path, help="Optional official Omniphony Studio 0.8.0 executable")
    opt = parser.parse_args()
    opt.folder.mkdir(parents=True)
    listener = studio(opt.studio.resolve(strict=True), opt.folder) if opt.studio else nullcontext()
    with editor(opt.app, opt.folder / "editor", opt.plugins, "audio") as session, listener as passive:
        asyncio.run(exercise(opt.app / "AudioControlAPI.exe", session, opt.folder, passive))
