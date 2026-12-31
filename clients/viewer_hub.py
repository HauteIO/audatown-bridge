# SPDX-License-Identifier: GPL-3.0-only
"""JSON-RPC viewer relay. No editor token, audio mapping or arbitrary command forwarding."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import struct
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import acwire as ac
import spatial_output
from audatown import Audatown, AudatownError, Clock, FrameRate, SyncProfile, calibrate
from audatown.diagnostics import ClockStats

TRANSPORT = {"transport.seek", "transport.stop", "transport.resume", "transport.pause"}
ROLES = ("viewer", "transport")


def arguments(sub):
    serve = sub.add_parser(
        "serve", help="Run the multi-viewer WebSocket relay and optional outbound OSC"
    )
    serve.add_argument(
        "--listen",
        default="127.0.0.1",
        help="Local IPv4, or explicit private LAN address with TLS",
    )
    serve.add_argument(
        "--port",
        type=int,
        default=8765,
        help="WebSocket port, or 0 for an ephemeral port",
    )
    serve.add_argument(
        "--allow-transport", action="store_true", help="Issue a separate transport key"
    )
    serve.add_argument(
        "--allow-lan",
        action="store_true",
        help="Allow the explicit private LAN destination",
    )
    serve.add_argument("--cert", type=Path)
    serve.add_argument("--tls-key", type=Path)
    serve.add_argument(
        "--origin",
        action="append",
        default=[],
        help="Additional trusted browser origin",
    )
    serve.add_argument("--osc-to", help="Optional outbound clock only, IPv4:port")
    serve.add_argument(
        "--seconds", type=float, default=0, help="Optional bounded run for diagnostics"
    )
    serve.add_argument(
        "--follow-stdin",
        action="store_true",
        help="Exit cleanly on one input byte or EOF, for launchers",
    )
    serve.add_argument(
        "--expect-session", help="Fail if the chosen editor instance was replaced."
    )
    serve.add_argument(
        "--expect-project", help="Fail if the chosen project was replaced."
    )
    serve.add_argument(
        "--require-match",
        action="store_true",
        help="Require a live persistent track match at startup.",
    )
    spatial_output.arguments(serve)
    diagnose = sub.add_parser(
        "diagnose", help="Measure the local clock without starting or changing playback"
    )
    diagnose.add_argument("--seconds", type=float, default=3)
    for parser in (serve, diagnose):
        parser.add_argument("--hz", type=int, default=120)
        parser.add_argument(
            "--fps",
            default="24",
            help="Picture rate, e.g. 23.976, 25, 29.97df or 59.94df",
        )
        parser.add_argument("--start-tc", help="Timecode assigned to video frame zero")
        parser.add_argument(
            "--offset-ms", type=float, default=0, help="Media origin offset"
        )
        parser.add_argument(
            "--lead-ms", type=float, default=0, help="Measured display lead"
        )
    key = sub.add_parser(
        "viewer-key", help="Print one private viewer key for an active relay"
    )
    key.add_argument("--role", choices=ROLES, default="viewer")
    key.add_argument("--port", type=int, default=8765)
    calibration = sub.add_parser(
        "calibrate", help="Estimate lead from measured visual minus audio delays in ms"
    )
    calibration.add_argument("offsets", nargs="+", type=float)


def _profile(args):
    if not 1 <= args.hz <= 240 or not 0 <= args.seconds <= 86400:
        raise ValueError(
            "Choose 1 to 240 Hz and a finite duration from 0 to 86400 seconds."
        )
    rate = FrameRate.parse(args.fps)
    start = rate.parse_timecode(args.start_tc) if args.start_tc else 0
    return SyncProfile(rate, args.lead_ms, round(args.offset_ms * 1_000_000), start)


def _clock_path(session):
    return (
        session
        if session.name.endswith(".clock")
        else session.with_name(session.name + ".clock")
    )


def _run_ticks(clock, settings, hz, seconds, stopped, consume):
    """High-resolution producer. Skip missed deadlines and never extrapolate across gaps."""
    step = round(1e9 / hz)
    start = deadline = time.perf_counter_ns()
    finish = start + round(seconds * 1e9) if seconds else None
    while not stopped.is_set() and (finish is None or deadline < finish):
        now = time.perf_counter_ns()
        if now < deadline:
            time.sleep((deadline - now) / 1e9)
        before = time.perf_counter_ns()
        frame = clock.sample(settings.lead_ms)
        cost = time.perf_counter_ns() - before
        consume(frame, before, cost)
        deadline += max(1, (before - deadline) // step + 1) * step


def diagnose(args):
    profile = _profile(args)
    if not 0 < args.seconds <= 300:
        raise ValueError("Measure a time window from 0 to 300 seconds.")
    stats = ClockStats(args.hz, window=max(2, round(args.seconds * args.hz) + 1))
    with Clock(_clock_path(args.session)) as clock:
        _run_ticks(
            clock, profile, args.hz, args.seconds, threading.Event(), stats.observe
        )
        return dict(
            **stats.report(),
            backend=clock.backend,
            contentions=clock.contentions,
            lastPicture=profile.project(stats.previous) if stats.previous else None,
        )


def _ipv4(text, allow_lan):
    ip = ipaddress.IPv4Address(text)
    if not ip.is_loopback:
        lan = any(
            ip in ipaddress.ip_network(n)
            for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        )
        if not allow_lan or not lan or int(ip) % 256 == 255:
            raise ValueError(
                "Only loopback or an explicit private unicast address with --allow-lan is accepted."
            )
    return ip


def _osc_destination(text, allow_lan):
    if not text:
        return None
    host, _, port = text.partition(":")
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Choose an OSC destination of the form IPv4:port.")
    return str(_ipv4(host, allow_lan)), int(port)


def _osc_string(text):
    raw = text.encode("ascii") + b"\0"
    return raw + b"\0" * (-len(raw) % 4)


def osc_clock(data):
    """OSC 1.0 core types. Exact nanoseconds are sent separately from approximate seconds."""
    seconds = (
        float(data["positionNs"]) / 1e9 if data["positionNs"] is not None else -1.0
    )
    fields = ("positionNs", "timecode", "state", "quality", "epoch", "frame")
    return (
        _osc_string("/audiocontrol/clock")
        + _osc_string(",fssssss")
        + struct.pack(">f", seconds)
        + b"".join(_osc_string(data[name] or "") for name in fields)
    )


def _pair_path(session, port):
    if not 1 <= port <= 65535:
        raise ValueError("Invalid local viewer port.")
    return session.with_name(session.name + f".viewer-{port}")


def viewer_key(session, port, role):
    with _pair_path(session, port).open("rb") as f:
        blob = f.read(8193)
    if len(blob) > 8192 or not blob.startswith(b"ACV1"):
        raise ValueError("Invalid viewer key descriptor.")
    record = json.loads(ac._secure(blob[4:], ac.unprotect))
    if (
        record.get("started") != ac.process_birth(record.get("pid"))
        or role not in record["keys"]
        or record["sessionId"] != ac.load_session(session)["sessionId"]
    ):
        raise ValueError("The requested role or editor session is unavailable.")
    return {"role": role, "url": record["url"], "token": record["keys"][role]}


def _encode(data):
    return ac.pack(data).decode("utf-8")


def _message(raw):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    if not isinstance(raw, str):
        raise TypeError
    req = json.loads(raw, object_pairs_hook=unique)
    if (
        not isinstance(req, dict)
        or set(req) - {"id", "method", "params", "jsonrpc"}
        or req.get("jsonrpc") != "2.0"
        or type(req.get("id")) not in (str, int)
        or len(str(req["id"])) > 80
        or not isinstance(req.get("method"), str)
        or not isinstance(req.get("params", {}), dict)
    ):
        raise ValueError
    return req["id"], req["method"], req.get("params", {})


def _result(ident, data):
    return {"jsonrpc": "2.0", "id": ident, "result": data}


def _error(ident, code, message):
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def _notification(method, data):
    return _encode({"jsonrpc": "2.0", "method": method, "params": data})


class Peer:
    """One replaceable clock packet and a bounded queue for replies and changes."""

    def __init__(self, socket_, role):
        self.socket, self.role = socket_, role
        self.clock = self.events = False
        self.reset = False
        self.pending = asyncio.Event()
        self.latest = None
        self.dropped = 0
        self.outbox = asyncio.Queue(maxsize=32)

    def send(self, payload, *, tick=False):
        if tick:
            self.dropped += int(self.latest is not None)
            self.latest = payload
        elif self.outbox.full():
            self.socket.transport.close()
            return
        else:
            self.outbox.put_nowait(payload)
        self.pending.set()

    async def writer(self):
        while True:
            await self.pending.wait()
            self.pending.clear()
            while not self.outbox.empty():
                await asyncio.wait_for(self.socket.send(self.outbox.get_nowait()), 3)
            if self.latest is not None:
                payload, self.latest = self.latest, None
                await asyncio.wait_for(self.socket.send(payload), 3)


class ViewerHub:
    def __init__(self, args):
        self.args = args
        self.profile = _profile(args)
        self.client = Audatown(args.session)
        info = self.client.session()
        self.scope = self.client._context(info)
        for name, value in (
            ("sessionId", args.expect_session),
            ("projectId", args.expect_project),
        ):
            if value is not None and value != self.scope[name]:
                raise ValueError(
                    "The chosen editor or project changed. Select it again."
                )
        self.services = self.client.capabilities()["services"]
        self.keys = {"viewer": secrets.token_hex(32)}
        if args.allow_transport:
            if "transport" not in info["grants"]:
                raise ValueError("This editor session has no transport grant.")
            self.keys["transport"] = secrets.token_hex(32)
        self.peers = set()
        self.command = asyncio.Lock()
        self.stop = threading.Event()
        self.stats = ClockStats(args.hz)
        self.quality = None
        self.previous = None
        self.sequence = 0
        self.osc_drops = self.skipped = 0
        self.osc_to = _osc_destination(args.osc_to, args.allow_lan)
        self.omni_to = _osc_destination(args.omniphony_to, False)
        self.adm_to = [_osc_destination(item, False) for item in args.adm_to]
        endpoints = [p for p in (self.osc_to, self.omni_to, *self.adm_to) if p]
        if (
            len(endpoints) != len(set(endpoints))
            or len(self.adm_to) > 4
            or None in self.adm_to
        ):
            raise ValueError(
                "Use separate destinations for each viewer protocol and up to four ADM-OSC viewers."
            )
        self.spatial = spatial_output.load(args, self.services)
        self.osc = None
        self.clock = None
        self.ready = asyncio.Event()
        self.sample_error = None
        self.stop_async = asyncio.Event()
        self.tick_pending = threading.Event()

    def send_osc(self, packet, destination):
        try:
            self.osc.sendto(packet, destination)
        except OSError:
            self.osc_drops += 1

    def send_spatial(self, packets):
        for kind, packet in packets:
            if kind == "studio":
                self.send_osc(packet, self.omni_to)
            elif kind == "adm":
                for destination in self.adm_to:
                    self.send_osc(packet, destination)

    def sample(self, frame, when, cost):
        try:
            self._sample(frame, when, cost)
        except Exception as error:  # noqa: BLE001 - re-raised on the main task
            self.sample_error = error
            self.stop_async.set()
            self.ready.set()

    def _sample(self, frame, when, cost):
        self.tick_pending.clear()
        if self.stop.is_set():
            return
        if frame.time_ns is not None and (
            str(frame.session_id) != self.scope["sessionId"]
            or str(frame.project_id) != self.scope["projectId"]
        ):
            self.stop_async.set()
            return
        self.stats.observe(frame, when, cost)
        self.quality = frame.quality
        self.sequence += 1
        picture = self.profile.project(frame)
        data = dict(
            **self.scope,
            seq=str(self.sequence),
            monotonicNs=str(when),
            positionNs=None if frame.time_ns is None else str(frame.time_ns),
            state=frame.state,
            quality=frame.quality,
            epoch=str(frame.epoch),
            streamId=str(frame.stream_id),
            clockSequence=str(frame.sequence),
            discontinuity=frame.discontinuous_from(self.previous),
            frame=None if picture is None else str(picture[0]),
            timecode=picture[1] if picture else None,
        )
        if frame.time_ns is not None:
            self.previous = frame
        if self.osc_to:
            self.send_osc(osc_clock(data), self.osc_to)
        if self.spatial:
            self.send_spatial(self.spatial.project(data, frame))
        if self.peers:
            message = _notification("clock", data)
            for peer in self.peers:
                if peer.clock:
                    peer.send(message, tick=True)
        self.ready.set()

    def follow_stdin(self, loop):
        try:
            os.read(sys.stdin.fileno(), 1)
        except OSError:
            pass
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(self.stop_async.set)

    def producer(self, loop):
        def publish(frame, when, cost):
            if self.tick_pending.is_set():
                self.skipped += 1
                return
            self.tick_pending.set()
            loop.call_soon_threadsafe(self.sample, frame, when, cost)

        try:
            _run_ticks(
                self.clock,
                self.profile,
                self.args.hz,
                self.args.seconds,
                self.stop,
                publish,
            )
        finally:
            loop.call_soon_threadsafe(self.stop_async.set)

    async def editor(self, func, *args):
        # One serialized control path. Clock publication never waits for this lock.
        async with self.command:
            return await asyncio.to_thread(func, *args)

    def state(self):
        info = self.client.session()
        return {
            key: info[key]
            for key in ("sessionId", "projectId", "revision", "durationNs", "transport")
        }

    def snapshot(self):
        info = self.state()
        if self.services.get("control") == 1:
            raw = self.client._send("control.snapshot", {**self.scope, "detail": True})
            if info["revision"] != raw["revision"]:
                raise AudatownError("STALE_REVISION", "The project changed.")
            info["tracks"] = [
                {
                    k: row[k]
                    for k in (
                        "id",
                        "key",
                        "name",
                        "channels",
                        "rate",
                        "color",
                        "mute",
                        "solo",
                        "volume",
                        "pan",
                        "start",
                        "end",
                        "clips",
                    )
                    if k in row
                }
                for row in raw["tracks"]
            ]
            view = raw.get("viewport", {})
            info["viewport"] = {
                k: view[k] for k in ("start", "span", "follow", "pinned") if k in view
            }
        else:
            info["tracks"] = self.client.tracks()
        return info

    def change(self, method, params):
        names = {
            "sessionId",
            "projectId",
            "expectedRevision",
            "expectedEpoch",
            "requestKey",
        }
        if method == "transport.seek":
            names.update({"mode", "targetNs"})
        if set(params) != names or any(type(v) is not str for v in params.values()):
            raise ValueError
        if any(params.get(k) != v for k, v in self.scope.items()):
            raise AudatownError("STALE_PROJECT", "Invalid scope.")
        if not re.fullmatch("[0-9a-f]{32}", params["requestKey"]):
            raise ValueError
        op = self.client._send(method, params, change=True)
        return self.client._observe(self.scope, op, self.client.timeout)

    async def mixer(self):
        # Refresh the lightweight track state independently. No PCM, project paths
        # or track names leave the relay. Do not retain stale assignments on error.
        scene = self.spatial.scene
        errors = 0
        while not self.stop.is_set():
            try:
                state = await self.editor(
                    self.client._send,
                    "control.snapshot",
                    {**self.scope, "detail": False},
                )
                scene.update_mix(state["tracks"])
                errors = 0
            except AudatownError as error:
                scene.update_mix([])
                errors += 1
                if errors >= 4 or error.code in (
                    "STALE_PROJECT",
                    "STALE_SESSION",
                    "PROJECT_CLOSED",
                ):
                    raise
            await asyncio.sleep(1 / 30)

    async def events(self):
        cursor = detail = None
        failures = 0
        while not self.stop.is_set():
            watch = [p for p in self.peers if p.events]
            try:
                if self.quality == "offline":
                    # Reopen the read-only credential only if the pinned control session is still alive.
                    await self.editor(self.state)
                    await asyncio.to_thread(self.clock.reconnect)
                if watch:
                    if cursor is None:
                        cursor = (await self.editor(self.client.bridge_info))[
                            "lastEventId"
                        ]
                    events = await self.editor(
                        self.client._send,
                        "events.list",
                        {**self.scope, "after": cursor},
                    )
                    cursor = events["next"]
                    batch = {"core": events, **self.scope}
                    if self.services.get("timeline") == 1:
                        params = dict(self.scope)
                        if detail is not None:
                            params["after"] = detail
                        updates = await self.editor(
                            self.client._send, "timeline.events", params
                        )
                        batch["timeline"] = updates
                        detail = updates["cursor"]
                    changed = (
                        events["items"]
                        or events["gap"]
                        or batch.get("timeline", {}).get("items")
                        or batch.get("timeline", {}).get("reset")
                    )
                    payload = _notification("events", batch) if changed else None
                    initial = None
                    for peer in watch:
                        if peer not in self.peers or not peer.events:
                            continue
                        if peer.reset:
                            # A new subscriber needs its own snapshot boundary even
                            # when other viewers already consumed the first reset.
                            if initial is None:
                                start = {
                                    **self.scope,
                                    "reset": True,
                                    "core": {**events, "items": []},
                                }
                                if "timeline" in batch:
                                    start["timeline"] = {
                                        **batch["timeline"],
                                        "items": [],
                                        "reset": True,
                                    }
                                initial = _notification("events", start)
                            peer.reset = False
                            peer.send(initial)
                        elif payload:
                            peer.send(payload)
                else:
                    cursor = detail = None
                failures = 0
            except AudatownError as exc:
                failures += 1
                if failures >= 4 or exc.code in (
                    "STALE_PROJECT",
                    "STALE_SESSION",
                    "PROJECT_CLOSED",
                ):
                    self.stop_async.set()
                    break
            await asyncio.sleep(0.1 if watch else 0.25)

    async def request(self, peer, method, params):
        if method == "viewer.subscribe":
            if set(params) - {"clock", "events"} or not all(
                type(v) is bool for v in params.values()
            ):
                raise ValueError
            peer.clock, peer.events = (
                params.get("clock", True),
                params.get("events", False),
            )
            peer.reset = peer.events
            if not peer.clock:
                peer.latest = None
            return {"clock": peer.clock, "events": peer.events, "reset": peer.events}
        if method in TRANSPORT:
            if peer.role != "transport":
                raise AudatownError("FORBIDDEN", "Viewer is read only.")
            return await self.editor(self.change, method, params)
        if params:
            raise ValueError
        if method == "viewer.ping":
            return {"monotonicNs": str(time.perf_counter_ns())}
        if method == "viewer.diagnostics":
            return dict(
                **self.stats.report(),
                contentions=self.clock.contentions,
                viewers=len(self.peers),
                superseded=peer.dropped,
                skipped=self.skipped,
                matched=self.spatial.scene.matched if self.spatial else 0,
                sceneFrames=self.spatial.sent if self.spatial else 0,
                oscDrops=self.osc_drops,
            )
        if method == "viewer.snapshot":
            return await self.editor(self.snapshot)
        if method == "viewer.state":
            return await self.editor(self.state)
        raise AudatownError("UNSUPPORTED", "Unknown viewer method.")

    async def incoming(self, peer):
        async for message in peer.socket:
            ident = None
            try:
                ident, method, params = _message(message)
                response = _result(ident, await self.request(peer, method, params))
            except (TypeError, ValueError, RecursionError, OverflowError):
                response = _error(ident, -32602, "BAD_REQUEST")
            except AudatownError as exc:
                response = _error(
                    ident, -32601 if exc.code == "UNSUPPORTED" else -32001, exc.code
                )
            data = _encode(response)
            if len(data.encode("utf-8")) > 2**20:
                data = _encode(_error(ident, -32002, "TOO_LARGE"))
            peer.send(data)

    async def connect(self, ws):
        from websockets.exceptions import ConnectionClosed

        peer = None
        tasks = set()
        try:
            if ws.request.path != "/" or len(self.peers) >= 24:
                await ws.close(1008, "Unavailable")
                return
            ident, method, args = _message(await asyncio.wait_for(ws.recv(), 4))
            token = args.get("token")
            if (
                method != "viewer.hello"
                or set(args) != {"token"}
                or not isinstance(token, str)
                or not re.fullmatch("[0-9a-f]{64}", token)
            ):
                raise ValueError
            role = next(
                (
                    role
                    for role, expected in self.keys.items()
                    if secrets.compare_digest(expected, token)
                ),
                None,
            )
            if not role or len(self.peers) >= 24:
                raise ValueError
            peer = Peer(ws, role)
            self.peers.add(peer)
            hello = dict(
                **self.scope,
                version=1,
                role=role,
                hz=self.args.hz,
                fps=self.args.fps,
                leadMs=self.profile.lead_ms,
                offsetNs=str(self.profile.offset_ns),
                startFrame=str(self.profile.start_frame),
                scene=self.spatial.info() if self.spatial else None,
                timeline=self.services.get("timeline", 0),
            )
            await ws.send(_encode(_result(ident, hello)))
            tasks = {
                asyncio.create_task(peer.writer()),
                asyncio.create_task(self.incoming(peer)),
            }
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (ValueError, RecursionError, TypeError, TimeoutError):
            await ws.close(1008, "Pairing or request failed")
        except (OSError, ConnectionClosed):
            pass
        finally:
            self.peers.discard(peer)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def serve(self, output):
        from websockets.asyncio.server import serve

        args = self.args
        if self.spatial and self.spatial.scene.linked:
            state = await self.editor(
                self.client._send, "control.snapshot", {**self.scope, "detail": False}
            )
            self.spatial.scene.update_mix(state["tracks"])
        if args.require_match and not (self.spatial and self.spatial.scene.matched):
            raise ValueError("No matching linked track in this project.")
        address = _ipv4(args.listen, args.allow_lan)
        if not 0 <= args.port <= 65535 or bool(args.cert) != bool(args.tls_key):
            raise ValueError("Check the server port and TLS certificate/key pair.")
        if not address.is_loopback and not args.cert:
            raise ValueError("A LAN listener requires --cert and --tls-key for WSS.")
        origins = [None, "null"] if address.is_loopback else [None]
        for origin in args.origin:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("Supply the exact browser origin, without a path.")
            origins.append(origin)
        tls = None
        if args.cert:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(args.cert, args.tls_key)
        async with serve(
            self.connect,
            str(address),
            args.port,
            origins=origins,
            ssl=tls,
            compression=None,
            open_timeout=5,
            close_timeout=2,
            ping_timeout=10,
            max_size=8192,
            max_queue=8,
            write_limit=65536,
        ) as server:
            port = server.sockets[0].getsockname()[1]
            url = f"{'wss' if tls else 'ws'}://{address}:{port}/"
            record = {
                "url": url,
                "sessionId": self.scope["sessionId"],
                "keys": self.keys,
                "started": ac.process_birth(os.getpid()),
                "pid": os.getpid(),
            }
            encoded = b"ACV1" + ac._secure(ac.pack(record), ac.protect)
            path = _pair_path(args.session, port)
            loop = asyncio.get_running_loop()
            with Clock(_clock_path(args.session)) as clock:
                self.clock = clock
                sender = threading.Thread(
                    target=self.producer, args=(loop,), daemon=True
                )
                watch = asyncio.create_task(self.events())
                waiter = asyncio.create_task(self.stop_async.wait())
                workers = {watch, waiter}
                if self.spatial and self.spatial.scene.linked:
                    workers.add(asyncio.create_task(self.mixer()))
                try:
                    if self.osc_to or self.omni_to or self.adm_to:
                        self.osc = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                        self.osc.setblocking(False)
                    sender.start()
                    await asyncio.wait_for(self.ready.wait(), 4)
                    if self.sample_error:
                        raise self.sample_error
                    ac._write_private(path, encoded)
                    output(
                        {
                            "ok": True,
                            "url": url,
                            "roles": list(self.keys),
                            "hz": args.hz,
                            "fps": args.fps,
                            "sessionId": self.scope["sessionId"],
                            "scene": self.spatial.info() if self.spatial else None,
                            "admOsc": self.adm_to,
                            "omniphony": self.omni_to,
                            "osc": self.osc_to,
                        }
                    )
                    if args.follow_stdin:
                        threading.Thread(
                            target=self.follow_stdin, args=(loop,), daemon=True
                        ).start()
                    done, _ = await asyncio.wait(
                        workers, return_when=asyncio.FIRST_COMPLETED
                    )
                    if self.sample_error:
                        raise self.sample_error
                    for task in done:
                        task.result()
                finally:
                    self.stop.set()
                    if sender.ident is not None:
                        await asyncio.to_thread(sender.join, 2)
                    for task in workers:
                        task.cancel()
                    await asyncio.gather(*workers, return_exceptions=True)
                    if self.osc:
                        if self.spatial:
                            self.send_spatial(self.spatial.clear())
                        self.osc.close()
                    with contextlib.suppress(OSError):
                        if path.read_bytes() == encoded:
                            path.unlink()


def command(args, output):
    if args.action == "serve":

        async def run():
            hub = ViewerHub(args)
            try:
                await hub.serve(output)
            finally:
                if hub.spatial:
                    hub.spatial.scene.close()

        asyncio.run(run())
        return 0
    if args.action == "viewer-key":
        output(viewer_key(args.session, args.port, args.role))
    elif args.action == "diagnose":
        output(diagnose(args))
    elif args.action == "calibrate":
        output(calibrate(args.offsets))
    else:
        raise ValueError("Unknown command.")
    return 0
