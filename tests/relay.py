# SPDX-License-Identifier: GPL-3.0-only
"""Isolated WebSocket, OSC, transport and clock fan-out tests. No private keys in output."""

import argparse
import asyncio
import contextlib
import json
import secrets
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

ROOT = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests"), str(ROOT / "clients")]
from isolated import editor
import acwire as ac
from audatown import AudatownError, Viewer as SDKViewer, instance_path, sessions


class Viewer:
    def __init__(self, ws):
        self.socket = ws
        self.id = 0
        self.samples, self.events = [], []

    async def read(self):
        message = json.loads(await asyncio.wait_for(self.socket.recv(), 6))
        if "method" in message:
            if message["method"] == "clock":
                self.samples.append(message["params"])
            elif message["method"] == "events":
                self.events.append(message["params"])
        return message

    async def rpc(self, method, expect=None, **params):
        self.id += 1
        await self.socket.send(json.dumps(dict(jsonrpc="2.0", id=self.id, method=method, params=params)))
        while True:
            result = await self.read()
            if "id" not in result:
                continue
            assert result["id"] == self.id
            if expect:
                assert result["error"]["message"] == expect, result
                return None
            assert "result" in result, result
            return result["result"]

    async def until(self, condition, timeout=5):
        end = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < end, "Viewer feed timed out"
            await self.read()


def unpack(packet):
    def text():
        nonlocal packet
        n = packet.index(b"\0")
        value = packet[:n].decode("ascii")
        packet = packet[(n // 4 + 1) * 4:]
        return value

    assert text() == "/audiocontrol/clock" and text() == ",fssssss"
    seconds, = struct.unpack(">f", packet[:4])
    packet = packet[4:]
    fields = [text() for _ in range(6)]
    assert not packet
    return seconds, fields


async def exercise(binary, session, osc, ready):
    def key(role):
        response = subprocess.run([binary, "--session", session, "viewer-key", "--role", role,
                                   "--port", str(urlsplit(ready["url"]).port)], capture_output=True, timeout=10)
        assert response.returncode == 0
        return json.loads(response.stdout)["token"]

    read_key, control_key = await asyncio.gather(*(asyncio.to_thread(key, role) for role in ready["roles"]))
    assert read_key != control_key and ac.load_session(session)["token"] not in (read_key, control_key)
    uri = ready["url"]
    async with SDKViewer.connect(uri, read_key) as reader, SDKViewer.connect(uri, control_key) as ctrl:
        await reader.subscribe(clock=True, events=True)
        assert reader.hello["role"] == "viewer" and ctrl.hello["role"] == "transport"
        try:
            await reader.transport("stop")
            raise AssertionError("Reader used transport")
        except AudatownError as err:
            assert err.code == "FORBIDDEN"
        assert (await ctrl.transport("seek", position_ns=1250000000))["status"] == "observed"
        await asyncio.sleep(.2)
        assert (await asyncio.wait_for(reader.next_frame(), 3))["positionNs"] == "1250000000"
        assert reader.superseded > 0 and (await reader.diagnostics())["viewers"] == 2
        assert (await reader.snapshot())["tracks"]
        assert (await asyncio.wait_for(reader.next_event(), 3))["projectId"] == reader.hello["projectId"]
        print("Python viewer SDK, coalescing, permissions, transport and events passed", flush=True)
    try:
        async with connect(uri, origin="https://invalid.example", proxy=None):
            raise AssertionError("Unexpected browser origin")
    except InvalidStatus:
        pass
    async with connect(uri, proxy=None) as rejected:
        try:
            await Viewer(rejected).rpc("viewer.hello", token="0" * 64)
            raise AssertionError("Pairing should have failed")
        except ConnectionClosed:
            pass
    async with contextlib.AsyncExitStack() as stack:
        peers = [Viewer(await stack.enter_async_context(connect(uri, proxy=None, max_queue=128, close_timeout=1))) for _ in range(4)]
        feed, aux, idle, operator = peers
        for viewer in peers:
            writable = viewer is operator
            reply = await viewer.rpc("viewer.hello", token=control_key if writable else read_key)
            assert reply["role"] == ("transport" if writable else "viewer")
            assert reply["sessionId"] == ready["sessionId"]
        await feed.rpc("viewer.subscribe", clock=True, events=True)
        await aux.rpc("viewer.subscribe", clock=True)
        await idle.rpc("viewer.subscribe", clock=True)
        await operator.rpc("viewer.subscribe", clock=False, events=False)
        await feed.rpc("transport.stop", expect="FORBIDDEN")
        await operator.rpc("audio.read", expect="UNSUPPORTED")
        await operator.rpc("control.save", expect="UNSUPPORTED")
        state = await operator.rpc("viewer.snapshot")
        assert "path" not in state and "map" not in state.get("viewport", {}) and len(state["tracks"]) == 1
        assert state["transport"]["state"] == "stopped"
        await feed.until(lambda: bool(feed.events))
        assert feed.events[0]["timeline"]["reset"]

        await aux.rpc("viewer.subscribe", clock=True, events=True)
        await aux.until(lambda: bool(aux.events))
        assert aux.events[0]["reset"] and aux.events[0]["timeline"]["reset"]

        async def change(method, **params):
            info = await operator.rpc("viewer.state")
            return await operator.rpc(method, sessionId=info["sessionId"], projectId=info["projectId"],
                                      expectedRevision=info["revision"], expectedEpoch=info["transport"]["epoch"],
                                      requestKey=secrets.token_hex(16), **params)

        applied = await change("transport.seek", targetNs="6250000000", mode="cursor")
        assert applied["status"] == "observed"
        await asyncio.gather(*(v.until(lambda v=v: v.samples and v.samples[-1]["positionNs"] == "6250000000")
                               for v in (feed, aux)))
        for v in (feed, aux):
            sample = v.samples[-1]
            assert sample["timecode"] == "01:00:06;07" and sample["frame"] == "187", sample
        await change("transport.seek", targetNs="7250000000", mode="play")
        await asyncio.gather(*(v.until(lambda v=v: len([s for s in v.samples if s["state"] == "playing"]) >= 100)
                               for v in (feed, aux)))
        async def steady(v):
            # Ignore open/seek warmup and require a contiguous live stream.
            begin = len(v.samples)
            await v.until(lambda: len(v.samples) >= begin + 480, timeout=9)
            span = v.samples[begin:]
            valid = [s for s in span if s["quality"] == "output_estimate"]
            gaps = len(span) - len(valid)
            seconds = (int(span[-1]["monotonicNs"]) - int(span[0]["monotonicNs"])) / 1e9
            assert len(valid) >= len(span) * 0.99
            assert all(int(b["positionNs"]) >= int(a["positionNs"]) for a, b in zip(valid, valid[1:]))
            return len(span), gaps, round((len(span) - 1) / seconds, 2)

        print("Continuous stream, readings, unavailable, Hz", await asyncio.gather(steady(feed), steady(aux)), flush=True)
        await change("transport.stop")
        await feed.until(lambda: any(e["core"]["items"] for e in feed.events))
        for v in (feed, aux):
            assert all(int(b["seq"]) > int(a["seq"]) for a, b in zip(v.samples, v.samples[1:]))
        diag = await operator.rpc("viewer.diagnostics")
        assert diag["viewers"] == 4 and diag["effectiveHz"] > 45
        print("Four simultaneous WebSocket clients with distinct roles, transport, events, OSC and timing", diag, flush=True)
        osc.settimeout(2)
        seconds, fields = unpack(osc.recv(2048))
        assert fields[2] == "stopped" and fields[3] == "cursor" and seconds == float(fields[0]) / 1e9


def run(app, session, folder):
    binary = app / "AudioControlAPI.exe"
    private = folder / "private"
    # Named aliases share a descriptor only inside this disposable test.
    ac.store_session(instance_path("studio", root=private), ac.load_session(session))
    rows = sessions(root=private)
    assert [r["instance"] for r in rows] == ["studio"]
    assert rows[0]["edit"] is False and rows[0]["audio"] is False
    assert "token" not in rows[0] and "channel" not in rows[0]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as osc:
        osc.bind(("127.0.0.1", 0))
        destination = f"127.0.0.1:{osc.getsockname()[1]}"
        cmd = [binary, "--session", session, "serve", "--port", "0", "--fps", "29.97df",
               "--start-tc", "01:00:00;00", "--allow-transport", "--osc-to", destination,
               "--hz", "120", "--seconds", "12"]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError(proc.stderr.read(700).decode(errors="replace"))
                ready = json.loads(line)
                assert ready["ok"] and "token" not in ready, ready.get("error")
                asyncio.run(exercise(binary, session, osc, ready))
                _, log = proc.communicate(timeout=14)
                assert proc.returncode == 0, log[:300]
                assert not list(session.parent.glob("*.viewer-*"))
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
    report = json.loads(subprocess.check_output([binary, "--session", session, "diagnose", "--seconds", "1"]))
    assert report["readings"] > 45 and report["quality"].get("cursor", 0) > 40
    print("Diagnostics", report, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("app", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--plugins", type=Path, required=True)
    opt = p.parse_args()
    opt.folder.mkdir(parents=True)
    with editor(opt.app, opt.folder / "editor", opt.plugins, access="transport") as descriptor:
        run(opt.app, descriptor, opt.folder)
