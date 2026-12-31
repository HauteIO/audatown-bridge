# SPDX-License-Identifier: GPL-3.0-only
"""AudioControl v0.1. Windows x64, Python 3.10+ and the standard library."""

from __future__ import annotations
import ctypes as C
from ctypes import wintypes as W
import json
import math
import os
from pathlib import Path
import re
import secrets
import struct
import time

if os.name != "nt" or C.sizeof(C.c_void_p) != 8:
    raise RuntimeError("AudioControl requires 64-bit Windows")
K = C.WinDLL("kernel32", use_last_error=True)
CRYPT = C.WinDLL("crypt32", use_last_error=True)
P, D, B, L, S = C.c_void_p, W.DWORD, W.BOOL, C.c_int64, W.LPCWSTR
PD = C.POINTER(D)
INVALID = C.c_void_p(-1).value
MAX = 1048576
BASE = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "AudatownAudioControl"
DEFAULT = BASE / "sesion.ac"


class Overlapped(C.Structure):
    _fields_ = [("internal", P), ("high", P), ("offset", L), ("event", P)]


class Blob(C.Structure):
    _fields_ = [("length", D), ("data", P)]


def bind(lib, name, result, *args):
    f = getattr(lib, name)
    f.restype, f.argtypes = result, list(args)
    return f


close = bind(K, "CloseHandle", B, P)
_open_process = bind(K, "OpenProcess", P, D, B, D)
_times = bind(K, "GetProcessTimes", B, P, P, P, P, P)
create = bind(K, "CreateFileW", P, S, D, D, P, D, D, P)
waitpipe = bind(K, "WaitNamedPipeW", B, S, D)
serverpid = bind(K, "GetNamedPipeServerProcessId", B, P, PD)
read = bind(K, "ReadFile", B, P, P, D, PD, P)
write = bind(K, "WriteFile", B, P, P, D, PD, P)
event = bind(K, "CreateEventW", P, P, B, B, S)
reset = bind(K, "ResetEvent", B, P)
wait = bind(K, "WaitForSingleObject", D, P, D)
cancel = bind(K, "CancelIoEx", B, P, P)
outcome = bind(K, "GetOverlappedResult", B, P, P, PD, B)
openmap = bind(K, "OpenFileMappingW", P, D, B, S)
mapview = bind(K, "MapViewOfFile", P, P, D, D, D, C.c_size_t)
unmap = bind(K, "UnmapViewOfFile", B, P)
openlock = bind(K, "OpenMutexW", P, D, B, S)
unlock = bind(K, "ReleaseMutex", B, P)
performance = bind(K, "QueryPerformanceCounter", B, C.POINTER(L))
frequency = bind(K, "QueryPerformanceFrequency", B, C.POINTER(L))
localfree = bind(K, "LocalFree", P, P)
protect = bind(CRYPT, "CryptProtectData", B, P, S, P, P, P, D, P)
unprotect = bind(CRYPT, "CryptUnprotectData", B, P, P, P, P, P, D, P)
freq = L()
if not frequency(C.byref(freq)) or freq.value <= 0:
    raise OSError("QPC is unavailable")
FREQ = freq.value


def ticks():
    t = L()
    performance(C.byref(t))
    return t.value


def pack(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _secure(data, method):
    buf = C.create_string_buffer(data)
    before, after = Blob(len(data), C.cast(buf, P)), Blob()
    if not method(C.byref(before), None, None, None, None, 1, C.byref(after)):
        raise C.WinError(C.get_last_error())
    try:
        return C.string_at(after.data, after.length)
    finally:
        C.memset(after.data, 0, after.length)
        localfree(after.data)
        C.memset(buf, 0, len(buf))


def _write_private(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + secrets.token_hex(8))
    try:
        with tmp.open("xb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def process_birth(pid):
    """Match the relay's Windows process instance after an unclean shutdown or PID reuse."""
    if type(pid) is not int or not 0 < pid <= 0xffffffff:
        raise ValueError("Invalid process.")
    handle = _open_process(0x00101000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        raise ValueError("The relay is not running.")
    try:
        times = [C.c_ulonglong() for _ in range(4)]
        if wait(handle, 0) != 0x102 or not _times(handle, *(C.byref(t) for t in times)):
            raise ValueError("The relay process is unavailable.")
        return str(times[0].value)
    finally:
        close(handle)


def store_session(path, session):
    check_session(session)
    path = Path(path)
    sid = int(session.get("sessionId", 0))
    if sid:
        # Parallel credentials for a viewer. No control token in this file.
        plain = struct.pack("<QI32s", sid, session["pid"], session["channel"].encode("ascii"))
        _write_private(path.with_name(path.name + ".clock"), b"ACR1" + _secure(plain, protect))
    _write_private(path, b"AC01" + _secure(pack(session), protect))


def open_clock(path=None):
    """Use only the read-only companion file. No pipe or session token required."""
    path = Path(path) if path else DEFAULT.with_name(DEFAULT.name + ".clock")
    with path.open("rb") as f:
        blob = f.read(4097)
    if len(blob) > 4096 or not blob.startswith(b"ACR1"):
        raise ValueError("Invalid clock credential")
    sid, pid, channel = struct.unpack("<QI32s", _secure(blob[4:], unprotect))
    if not sid or not pid or not re.fullmatch(rb"[0-9a-f]{32}", channel):
        raise ValueError("Corrupt clock credential")
    return ClockReader(dict(channel=channel.decode("ascii")), sid)


def load_session(path=DEFAULT):
    try:
        with Path(path).open("rb") as f:
            data = f.read(16385)
        if len(data) > 16384 or not data.startswith(b"AC01"):
            raise ValueError
        session = json.loads(_secure(data[4:], unprotect))
        check_session(session)
        return session
    except (OSError, ValueError, KeyError, TypeError):
        raise ConnectionError(
            "Open Audatown 4 and check AudioControl under Preferences > General."
        ) from None


def check_session(session):
    if (
        not re.fullmatch(r"[a-f0-9]{32}", session["channel"])
        or not re.fullmatch(r"[a-f0-9]{64}", session["token"])
        or type(session["pid"]) is not int
        or session["pid"] <= 0
    ):
        raise ValueError("Invalid session")


def _connect(session, timeout):
    check_session(session)
    name = "\\\\.\\pipe\\AudioControl." + session["channel"]
    end = time.monotonic() + timeout
    while True:
        # Overlapped IO and security identification only. Verify the expected
        # server PID before sending the capability token.
        h = create(name, 0xC0000000, 0, None, 3, 0x40000000 | 0x100000 | 0x10000, None)
        if h and h != INVALID:
            break
        err = C.get_last_error()
        if err not in (2, 231, 233) or time.monotonic() >= end:
            raise ConnectionError("The Audatown session is unavailable.")
        if err == 231:
            waitpipe(name, 80)
        else:
            time.sleep(0.025)
    pid = D()
    if not serverpid(h, C.byref(pid)) or pid.value != session["pid"]:
        close(h)
        raise ConnectionError("The listening process does not match this session.")
    return h


def _io(h, ev, length, payload=None, timeout=10.0):
    if not 0 < length <= MAX + 68:
        raise ValueError("Invalid length")
    buf = C.create_string_buffer(length) if payload is None else C.create_string_buffer(payload, length)
    action = read if payload is None else write
    offset, end = 0, time.monotonic() + timeout
    while offset < length:
        ov, n = Overlapped(), D()
        reset(ev)
        ov.event = ev
        success = action(h, C.byref(buf, offset), length - offset, C.byref(n), C.byref(ov))
        if not success:
            err = C.get_last_error()
            if err != 997:
                raise C.WinError(err)
            if wait(ev, max(0, int((end - time.monotonic()) * 1000))) != 0:
                cancel(h, C.byref(ov))
                outcome(h, C.byref(ov), C.byref(n), True)
                raise TimeoutError("Response timed out. Check the current state before retrying.")
            if not outcome(h, C.byref(ov), C.byref(n), False):
                raise C.WinError(C.get_last_error())
        if not n.value:
            raise ConnectionError("Channel disconnected")
        offset += n.value
    if payload is None:
        return buf.raw


def exchange(session, payload, timeout=2.0):
    """Send exactly one message. A mutation is never automatically retried."""
    if not 0 < len(payload) <= MAX:
        raise ValueError("Empty or oversized request")
    h = _connect(session, timeout)
    ev = event(None, True, False, None)
    if not ev:
        close(h)
        raise C.WinError(C.get_last_error())
    try:
        frame = struct.pack("<I", len(payload)) + session["token"].encode("ascii") + payload
        _io(h, ev, len(frame), frame)
        (length,) = struct.unpack("<I", _io(h, ev, 4))
        if not 0 < length <= MAX:
            raise ValueError("Invalid response")
        data = _io(h, ev, length)
        _io(h, ev, 1, b"\x01")
        return json.loads(data)
    finally:
        close(ev)
        close(h)


def request(session, method, params=None, timeout=2.0):
    return exchange(session, pack({"method": method, "params": {} if params is None else params}), timeout)


def data(session, method, params=None):
    reply = request(session, method, params)
    if not reply["ok"]:
        e = reply["error"]
        raise RuntimeError(f"{e['code']} · {e['message']}")
    return reply["data"]


def arguments(info, method, params=None):
    """Fill guards for a direct, newly requested action. MCP supplies its own."""
    args = dict(params or {})
    if method != "session.get":
        args.setdefault("sessionId", info["sessionId"])
        if method not in ("bridge.info", "bridge.capabilities"):
            args.setdefault("projectId", info["projectId"])
    if method in (
        "transport.seek",
        "transport.pause",
        "transport.resume",
        "transport.stop",
        "selection.set",
        "track.select",
        "clip.rename",
        "loop.set",
        "loop.clear",
    ):
        args.setdefault("expectedRevision", info["revision"])
        args.setdefault("requestKey", secrets.token_hex(16))
        if method.startswith(("transport.", "loop.")):
            args.setdefault("expectedEpoch", info["transport"]["epoch"])
    return args


def invoke(session, method, params=None):
    if method == "session.get":
        return request(session, method, params)
    info = data(session, "session.get")
    return request(session, method, arguments(info, method, params))


HEADER = struct.Struct("<IHHIIIIIIQQqQ")
SLOT = struct.Struct("<IIQQQQQqqQqqqqqddQII")
SIZE = 64 + 256 * 144
assert HEADER.size == 64 and SLOT.size == 144
STATES = ("stopped", "playing", "paused", "recording", "unknown")


def _validate_header(h, sid, now):
    if (
        h[:6] != (0x314D4341, 0, 1, 64, 144, 256)
        or h[6] > 256
        or h[7] >= 256
        or h[9] != sid
        or h[12] != FREQ
    ):
        raise ConnectionError("Incompatible clock header")
    if not (h[8] & 1) or not 0 <= now - h[11] <= FREQ // 4:
        raise ConnectionError("Clock disconnected or heartbeat missing")


def _record(buf, h, age):
    row = SLOT.unpack_from(buf, 64 + 144 * ((h[7] - 1 - age) & 255))
    if (
        row[0] != 144
        or row[2:4] != h[9:11]
        or not row[5]
        or row[9] != FREQ
        or row[18] >= len(STATES)
        or not math.isfinite(row[15])
        or not math.isfinite(row[16])
    ):
        raise ConnectionError("Invalid clock record")
    return row


def position(buf, sid, now, target):
    """Interpolate ONLY within an actual interval. Never extrapolate a seek."""
    h = HEADER.unpack_from(buf)
    _validate_header(h, sid, now)
    cursor = None
    output = None
    for age in range(h[6]):
        r = _record(buf, h, age)
        if not (r[1] & 1):
            break
        if not (r[1] & 2):
            if cursor is None:
                cursor = r
            if r[18] != 1 and r[7] <= target:
                break
        elif r[18] == 1 and r[19] > 0 and r[16] > 0 and r[7] <= target < r[8]:
            if output is None or (r[7], r[5]) > (output[7], output[5]):
                output = r
        if cursor and cursor[18] != 1 and cursor[7] <= target:
            break
        # The writer orders intervals within each contiguous generation.
        if output is not None and r[5] < output[5] and r[7] < output[7] and r[1] & 2:
            break
    r = output or cursor
    if r is None or (output is None and now - r[7] > FREQ // 4):
        return {
            "quality": "none",
            "positionNs": None,
            "state": "unknown",
            "projectId": str(h[10]) if h[10] else None,
        }
    pos = r[10]
    if output is not None:
        pos += (r[11] - r[10]) * (target - r[7]) // (r[8] - r[7])
    return {
        "quality": "output_estimate" if output else "cursor",
        "state": STATES[r[18]],
        "positionNs": str(pos),
        "projectId": str(r[3]),
        "epoch": str(r[6]),
        "sequence": str(r[5]),
        "streamId": str(r[4]) if r[4] else None,
        "projectRateHz": r[15],
        "deviceRateHz": r[16],
        "frames": r[19],
        "latencyNs": str(r[14]) if output else None,
        "discontinuity": bool(r[1] & 8),
        "gap": bool(r[1] & 16),
        "loop": [str(r[12]), str(r[13])] if r[1] & 4 else None,
        "presentQpc": str(r[7]),
        "endQpc": str(r[8]),
    }


class ClockReader:
    """Open once per viewer. A read never acquires the mutex with a wait."""

    def __init__(self, session, session_id=None):
        if not re.fullmatch("[0-9a-f]{32}", session["channel"]):
            raise ConnectionError("Incorrect clock channel")
        self.sid = int(session_id or data(session, "session.get")["sessionId"])
        self.memory = self.guard = self.view = self.buf = None
        self.contentions = 0
        base = "Local\\AudioControl." + session["channel"]
        self.memory = openmap(4, False, base + ".clock")
        self.guard = openlock(0x100001, False, base + ".lock")
        if self.memory and self.guard:
            self.view = mapview(self.memory, 4, 0, 0, SIZE)
        if not self.view:
            self.close()
            raise ConnectionError("Clock mapping is unavailable")

    def snapshot(self):
        if not self.view:
            raise ConnectionError("The reader is closed")
        status = wait(self.guard, 0)
        if status == 0:
            try:
                self.buf = C.string_at(self.view, SIZE)
            finally:
                unlock(self.guard)
        elif status == 0x80:
            self.buf = None
            unlock(self.guard)
            raise ConnectionError("The clock publisher abandoned the mapping")
        elif status == 258:
            self.contentions += 1
        else:
            raise C.WinError(C.get_last_error())
        return self.buf

    def sample(self, lead_ms=0.0):
        if not math.isfinite(lead_ms) or abs(lead_ms) > 1000:
            raise ValueError("The visual offset must be between -1000 and 1000 ms")
        buf = self.snapshot()
        now = ticks()
        if buf is None:
            return {"quality": "none", "positionNs": None, "state": "unknown", "projectId": None}
        return position(buf, self.sid, now, now + round(lead_ms * FREQ / 1000))

    def close(self):
        if self.view:
            unmap(self.view)
            self.view = None
        for h in (self.memory, self.guard):
            if h:
                close(h)
        self.memory = self.guard = self.buf = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
