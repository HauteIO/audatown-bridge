# SPDX-License-Identifier: GPL-3.0-only
"""Discover cooperating local instances without exposing private IPC credentials."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def instance_path(name: str = "default", *, root: Path | None = None) -> Path:
    """Resolve a friendly instance name. Use an explicit session path for anything else."""
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", name):
        raise ValueError("Choose an instance name of 1-48 ASCII letters, numbers, underscores or hyphens.")
    if re.fullmatch(r"(?i)con|prn|aux|nul|com[0-9]|lpt[0-9]", name):
        raise ValueError("Reserved Windows device name.")
    if root is None:
        from ._win import BASE

        root = BASE
    name = name.lower()
    return root / "sesion.ac" if name == "default" else root / "instances" / name / "sesion.ac"


def sessions(*, root: Path | None = None) -> list[dict[str, Any]]:
    """Only live descriptors with the expected Windows process ID and session."""
    from . import _win

    base = _win.BASE if root is None else root
    folder = base / "instances"
    candidates = ["default"]
    if folder.is_dir():
        candidates.extend(
            sorted(d.name for d in folder.iterdir() if d.is_dir() and d.name.lower() != "default")
        )
    result = []
    for name in candidates:
        try:
            path = instance_path(name, root=base)
            session = _win.load_session(path)
            reply = _win.request(session, "session.get", {}, 0.25)
            if not reply.get("ok"):
                continue
            data = reply["data"]
            if data["sessionId"] != session.get("sessionId"):
                continue
            item = {k: data[k] for k in ("sessionId", "projectId", "grants", "revision")}
            item.update(instance=name, pid=session["pid"], state=data["transport"]["state"], edit=False, audio=False)
            if data["projectId"]:
                scope = {k: data[k] for k in ("sessionId", "projectId")}
                caps = _win.request(session, "audio.capabilities", scope, 0.25)
                item["audio"] = "read" in caps.get("data", {}).get("allowed", [])
                project = _win.request(session, "control.snapshot", {**scope, "detail": False}, 0.6)
                if project.get("ok"):
                    if not all(project["data"].get(k) == v for k, v in scope.items()):
                        continue
                    item["edit"] = project["data"].get("edit") is True
                    item["project"] = project["data"]["project"]
                    item["trackCount"] = len(project["data"]["tracks"])
            result.append(item)
        except (OSError, KeyError, ValueError, TypeError):
            continue
    return result
