# SPDX-License-Identifier: GPL-3.0-only
"""Shared helper for explicit launches and tracking operation results."""

from __future__ import annotations
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import acwire as ac

FROZEN = getattr(sys, "frozen", False)


def launch(
    editor,
    access="read",
    session_path=ac.DEFAULT,
    media=None,
    project=None,
    profile=None,
    timeout=60,
    child_args=(),
    extra_env=None,
    options=None,
):
    """Start a cooperating build. No injection or changes to installed editors."""
    editor = Path(editor).absolute()
    session_path = Path(session_path).absolute()
    profile = Path(profile or session_path.parent / "Perfil").absolute()
    dll = editor.with_name("AudioControlBridge.dll")
    if not editor.is_file() or not dll.is_file():
        raise FileNotFoundError(
            "Place the integrated executable and AudioControlBridge.dll in the same folder."
        )
    if access not in ("read", "transport", "edit", "audio"):
        raise ValueError("Unknown access level")
    if project and media:
        raise ValueError("Choose either a project or an audio file.")
    profile.mkdir(parents=True, exist_ok=True)
    # Do not replace a descriptor owned by a live desktop session.
    if session_path.exists():
        try:
            active = ac.load_session(session_path)
            result = ac.request(active, "session.get", {}, 0.18)
        except (OSError, ValueError, TypeError):
            pass
        else:
            if result.get("ok"):
                raise ConnectionError(
                    "Audatown is already connected. Use the active session or close that editor before starting another."
                )
    env = dict(os.environ)
    # A launcher packaged with PyInstaller must not redirect Qt into its own runtime.
    if FROZEN:
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if extra_env:
        env.update(extra_env)
    session = {"channel": secrets.token_hex(16), "token": secrets.token_hex(32)}
    env.update(
        AUDIOCONTROL_CHANNEL=session["channel"],
        AUDIOCONTROL_TOKEN=session["token"],
        AUDIOCONTROL_SHA256=hashlib.sha256(dll.read_bytes()).hexdigest(),
        AUDIOCONTROL_ACCESS=access,
        AUDIOCONTROL_PROFILE=str(profile),
    )
    cmd = [str(editor), *map(str, child_args)]
    if media or project:
        file = Path(media or project).resolve(strict=True)
        if not file.is_file():
            raise ValueError("The selected file is invalid.")
        if media:
            cmd.extend(["--import-media-file", str(file)])
        else:
            cmd.append(str(file))
    kw = dict(
        cwd=editor.parent,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    kw.update(options or {})
    proc = subprocess.Popen(cmd, **kw)
    session["pid"] = proc.pid
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise ConnectionError(
                "The editor exited or activated another instance. Check for an existing Audatown session."
            )
        try:
            reply = ac.request(session, "session.get", {}, 0.18)
            if reply.get("ok"):
                session["sessionId"] = reply["data"]["sessionId"]
                ac.store_session(session_path, session)
                return proc, session
        except (ConnectionError, OSError):
            pass
        time.sleep(0.075)
    raise TimeoutError(
        "The editor is open but has not confirmed the bridge. Check the version and startup dialogs."
    )


def observe(session, reply, max_seconds=4):
    if not reply.get("ok") or not isinstance(reply.get("data"), dict):
        return reply
    body = reply["data"]
    if body.get("status") != "dispatched" or not body.get("operationId"):
        return reply
    end = time.monotonic() + max_seconds
    params = ac.arguments(
        ac.data(session, "session.get"), "operation.get", {"operationId": body["operationId"]}
    )
    while time.monotonic() < end:
        time.sleep(0.012)
        reply = ac.request(session, "operation.get", params)
        if not reply.get("ok") or reply["data"].get("status") != "dispatched":
            return reply
    return reply
