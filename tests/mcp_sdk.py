# SPDX-License-Identifier: GPL-3.0-only
"""Integration with the official Python SDK on an isolated silent test project."""

import argparse, asyncio, json, secrets, sys, time
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(binary, path, write, with_mix=False, unbound_mix=False):
    command = [str(binary)] if binary.suffix == ".exe" else [sys.executable, "-B", str(binary)]
    command.extend(["--session", str(path), "mcp"])
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with stdio_client(params) as (read, send), ClientSession(read, send) as client:
        init = await client.initialize()
        tools = await client.list_tools()
        mixer = with_mix or unbound_mix
        expected = 18 if mixer else 16
        assert len(tools.tools) == expected
        sdk = Path(__file__).absolute().parents[1]
        catalog = sdk / "clients/mcp-tools.json"
        actual_names = {tool.name for tool in tools.tools}
        assert actual_names == {t["name"] for t in json.loads(catalog.read_bytes())["tools"]
                                if (mixer or not t["name"].startswith("audatown_mix_"))
                                and not t["name"].startswith("audatown_split_")}
        seen = set()

        async def call(name, expect=True, **args):
            response = await client.call_tool("audatown_" + name, arguments=args)
            body = response.structuredContent
            assert body and body == json.loads(response.content[0].text)
            assert bool(response.isError) != expect and body["ok"] == expect, (name, body)
            seen.add(name)
            return body["data"] if expect else body["error"]

        s = await call("session_get")
        assert s["projectId"], s
        ctx = dict(sessionId=s["sessionId"], projectId=s["projectId"])
        tracks = (await call("tracks_list", **ctx))["items"]
        track = tracks[0]["trackId"]
        clips = (await call("clips_list", **ctx, trackId=track))["items"]
        assert clips and clips[0]["title"]
        assert (await call("effects_list", **ctx, limit=1))["items"]
        assert (await call("transport_get", **ctx))["state"] == "stopped"
        if unbound_mix:
            # The core fixture has no bindings. A mixer tool must not acquire a
            # track by display name or by guessing a key, even with edit access.
            mix = await call("mix_get", **ctx)
            assert len(mix["tracks"]) == 1
            first = mix["tracks"][0]
            assert first["trackId"] == track and not first["key"]
            rejected = await call(
                "mix_set", False, **ctx, expectedRevision=mix["revision"],
                requestKey=secrets.token_hex(16), trackId=track, key=secrets.token_hex(16),
                control="mute", value=not first["mute"],
            )
            assert rejected["code"] == ("STALE_TRACK" if mix["canEdit"] else "FORBIDDEN")
            assert (await call("mix_get", **ctx))["tracks"][0]["mute"] == first["mute"]
        if write:
            assert (
                len(tracks) == 1
                and tracks[0]["name"].startswith("Prueba reloj")
                and int(s["durationNs"]) >= 30000000000
            )

            async def change(m, expect=True, **extra):
                fresh = await call("session_get")
                guards = dict(**ctx, expectedRevision=fresh["revision"], requestKey=secrets.token_hex(12))
                if m.startswith(("transport_", "loop_")):
                    guards["expectedEpoch"] = fresh["transport"]["epoch"]
                result = await call(m, expect, **guards, **extra)
                if expect:
                    # An idempotent retry may already see the final status.
                    again = await call(m, True, **guards, **extra)
                    assert result["operationId"] == again["operationId"]
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        final = await call("operation_get", **ctx, operationId=result["operationId"])
                        if final["status"] == "observed":
                            return final
                        assert final["status"] in ("queued", "dispatched"), final
                        await asyncio.sleep(0.035)
                    raise TimeoutError(m)
                return result

            await change("loop_set", startNs="2000000000", endNs="3500000000")
            assert (await call("loop_get", **ctx))["active"]
            await change("loop_clear")
            assert not (await call("loop_get", **ctx))["active"]
            await change("track_select", trackId=track)
            await change("selection_set", startNs="500000000", endNs="2000000000")
            op = await change("transport_seek", targetNs="1500000000", mode="cursor")
            assert op["positionNs"] == "1500000000", op
            await change("transport_seek", targetNs="3000000000", mode="play")
            await asyncio.sleep(0.5)
            assert (await call("transport_get", **ctx))["state"] == "playing"
            await change("transport_pause")
            await change("transport_resume")
            await asyncio.sleep(0.35)
            await change("transport_stop")
            assert (await call("transport_get", **ctx))["state"] == "stopped"
            # Exercise the rename contract without approving any real change.
            if "rename" in s["grants"]:
                await change(
                    "clip_rename", trackId=track, clipId=clips[0]["clipId"], title=clips[0]["title"]
                )
            else:
                error = await change(
                    "clip_rename", False, trackId=track, clipId=clips[0]["clipId"], title="NOMBRE"
                )
                assert error["code"] == "FORBIDDEN", error
            if with_mix:
                # The extension harness has already bound the synthetic mono track.
                mix = await call("mix_get", **ctx)
                assert mix["canEdit"] and len(mix["tracks"]) == 1
                first = mix["tracks"][0]
                assert first["key"] and first["trackId"] == track
                for control in ("mute", "solo"):
                    for value in (True, False):
                        state = await call(
                            "mix_set", **ctx, expectedRevision=mix["revision"],
                            requestKey=secrets.token_hex(16), trackId=track,
                            key=first["key"], control=control, value=value,
                        )
                        assert state[control] == value
                        mix = await call("mix_get", **ctx)
                        assert mix["tracks"][0][control] == value
            assert len(seen) == expected, seen
        print(
            json.dumps(
                dict(
                    sdk=init.protocolVersion,
                    server=init.serverInfo.name,
                    tools=len(tools.tools),
                    called=sorted(seen),
                    writes=write,
                )
            )
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("binary", type=Path)
    p.add_argument("session", type=Path)
    p.add_argument("--silent-test-only", action="store_true")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--with-mix", action="store_true")
    group.add_argument("--unbound-mix", action="store_true")
    args = p.parse_args()
    asyncio.run(run(args.binary.resolve(), args.session.resolve(), args.silent_test_only,
                    args.with_mix, args.unbound_mix))
