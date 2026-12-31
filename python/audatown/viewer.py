# SPDX-License-Identifier: GPL-3.0-only
"""Cross-platform WebSocket viewer. No Windows session, editor keys or PCM permissions."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import secrets
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any
from urllib.parse import urlsplit

from .errors import AudatownError

Reply = dict[str, Any]


def _endpoint(url: str) -> None:
    target = urlsplit(url)
    local = target.hostname == "localhost"
    with suppress(ValueError):
        local = local or ipaddress.ip_address(target.hostname or "").is_loopback
    if (
        (target.scheme != "wss" and not (local and target.scheme == "ws"))
        or not target.hostname
        or target.port == 0
        or target.username is not None
        or target.password is not None
        or target.query
        or target.fragment
        or target.path not in ("", "/")
    ):
        raise ValueError("Use a local ws URL or trusted wss URL, without credentials or URL parameters.")


class Viewer:
    """A single-consumer, latest-frame subscription. Pair using Viewer.connect."""

    def __init__(self, socket: Any):
        self._socket = socket
        self._next = 0
        self._requests: dict[int, asyncio.Future[Reply]] = {}
        self._stream: asyncio.Queue[Reply | None] = asyncio.Queue(1)
        self._events: asyncio.Queue[Reply | None] = asyncio.Queue(32)
        self._scope: Reply = {}
        self._closed = False
        self.hello: Reply = {}
        self.superseded = 0

    @classmethod
    @asynccontextmanager
    async def connect(
        cls, url: str, key: str, *, tls: ssl.SSLContext | None = None
    ) -> AsyncIterator[Viewer]:
        """Pass the short-lived viewer key from viewer-key. Authentication happens inside the socket."""
        _endpoint(url)
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("Invalid viewer key.")
        if tls and (
            urlsplit(url).scheme != "wss" or tls.verify_mode != ssl.CERT_REQUIRED or not tls.check_hostname
        ):
            raise ValueError("Use a verifying WSS context.")
        from websockets.asyncio.client import connect

        extra = {"ssl": tls} if tls else {}
        async with connect(
            url,
            proxy=None,
            compression=None,
            open_timeout=5,
            close_timeout=2,
            max_size=1 << 20,
            max_queue=8,
            **extra,
        ) as ws:
            instance = cls(ws)
            receiver = asyncio.create_task(instance._receive())
            try:
                reply = await instance._rpc("viewer.hello", {"token": key})
                if reply.get("version") != 1 or reply.get("role") not in {"viewer", "transport"}:
                    raise AudatownError("UNSUPPORTED", "Unexpected viewer protocol or role.")
                instance._scope = {k: reply[k] for k in ("sessionId", "projectId")}
                instance.hello = reply
                yield instance
            finally:
                receiver.cancel()
                await asyncio.gather(receiver, return_exceptions=True)

    async def _receive(self) -> None:
        from websockets.exceptions import ConnectionClosed

        try:
            async for data in self._socket:
                message = json.loads(data)
                if message.get("jsonrpc") != "2.0":
                    break
                if "id" in message:
                    future = self._requests.get(message["id"])
                    if future is not None and not future.done():
                        future.set_result(message)
                    continue
                params = message["params"]
                if not self._scope or any(params.get(k) != v for k, v in self._scope.items()):
                    break
                if message["method"] == "clock":
                    if self._stream.full():
                        prev = self._stream.get_nowait()
                        if prev and prev.get("discontinuity"):
                            params["discontinuity"] = True
                        self.superseded += 1
                    self._stream.put_nowait(params)
                elif message["method"] == "events":
                    if self._events.full():
                        while not self._events.empty():
                            self._events.get_nowait()
                        params = {**params, "localGap": True}
                    self._events.put_nowait(params)
        except (ConnectionClosed, ValueError, TypeError, KeyError, AttributeError):
            pass
        finally:
            self._closed = True
            for future in self._requests.values():
                if not future.done():
                    future.set_exception(self._offline())
            for queue in (self._stream, self._events):
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)

    @staticmethod
    def _offline() -> AudatownError:
        return AudatownError("OFFLINE", "Disconnected. Verify any pending command before reconnecting.")

    async def _rpc(self, method: str, params: Reply | None = None) -> Reply:
        if self._closed:
            raise self._offline()
        if len(self._requests) >= 24:
            raise AudatownError("BUSY", "Too many pending calls.")
        self._next += 1
        ident = self._next
        pending = asyncio.get_running_loop().create_future()
        self._requests[ident] = pending
        try:
            payload = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}}
            await self._socket.send(json.dumps(payload, allow_nan=False))
            response = await asyncio.wait_for(pending, 10)
            if "error" in response:
                raise AudatownError(response["error"]["message"], "Viewer request rejected.")
            return response["result"]
        finally:
            self._requests.pop(ident, None)

    async def subscribe(self, *, clock: bool = True, events: bool = False) -> Reply:
        if type(clock) is not bool or type(events) is not bool:
            raise ValueError("Subscriptions use booleans.")
        return await self._rpc("viewer.subscribe", {"clock": clock, "events": events})

    async def _next_item(self, queue: asyncio.Queue[Reply | None]) -> Reply:
        if self._closed:
            raise self._offline()
        item = await queue.get()
        if item is None:
            raise self._offline()
        return item

    async def next_frame(self) -> Reply:
        return await self._next_item(self._stream)

    async def next_event(self) -> Reply:
        """Resnapshot on localGap, core.gap or timeline.reset."""
        return await self._next_item(self._events)

    async def snapshot(self) -> Reply:
        return await self._rpc("viewer.snapshot")

    async def diagnostics(self) -> Reply:
        return await self._rpc("viewer.diagnostics")

    async def state(self) -> Reply:
        return await self._rpc("viewer.state")

    async def transport(self, action: str, *, position_ns: int | None = None, play: bool = False) -> Reply:
        """Use one explicitly authorized transport action. Never retry automatically."""
        if self.hello.get("role") != "transport":
            raise AudatownError("FORBIDDEN", "The paired viewer is read-only.")
        if action not in ("pause", "resume", "stop", "seek") or type(play) is not bool:
            raise ValueError("Unknown action or invalid play flag.")
        extra: Reply = {}
        if action == "seek":
            if type(position_ns) is not int or not 0 <= position_ns < 2**63:
                raise ValueError("Pass nonnegative integer nanoseconds.")
            extra.update(targetNs=str(position_ns), mode="play" if play else "cursor")
        elif position_ns is not None or play:
            raise ValueError("Only seek takes a position or a play flag.")
        state = await self.state()
        return await self._rpc(
            "transport." + action,
            dict(
                **self._scope,
                **extra,
                expectedEpoch=state["transport"]["epoch"],
                expectedRevision=state["revision"],
                requestKey=secrets.token_hex(16),
            ),
        )
