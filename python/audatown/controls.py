# SPDX-License-Identifier: GPL-3.0-only
"""Typed local track and timeline controls for the optional editor extension."""

from __future__ import annotations

import contextlib
import itertools
import math
import re
import secrets
from collections.abc import Sequence
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .errors import AudatownError

if TYPE_CHECKING:
    from .client import Audatown

Reply = dict[str, Any]
_KEY = re.compile(r"[0-9a-f]{32}")
_RGB = re.compile(r"#[a-fA-F0-9]{6}")


def _key(value: str) -> str:
    if not isinstance(value, str) or not _KEY.fullmatch(value):
        raise ValueError("Expected a 32-character lowercase hex key.")
    return value


def _color(value: str) -> str:
    if not isinstance(value, str) or not _RGB.fullmatch(value):
        raise ValueError("Use #RRGGBB.")
    return value.upper()


def _frame(value: int) -> str:
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ValueError("Expected a positive integer frame index.")
    return str(value)


class TrackControls:
    """One authorized project. Supply the snapshot you reviewed for any edit.

    Client-side gates improve errors. Audatown enforces the grants and revision.
    A timed-out write has an unknown outcome and is never automatically repeated.
    """

    def __init__(self, client: Audatown):
        self._client = client
        self._scope = client._context(client.session())
        info = client._send("control.capabilities", self._scope)
        self._check_scope(info)
        if info.get("version") != 1:
            raise AudatownError("UNSUPPORTED", "Unsupported control protocol.")
        self.methods = frozenset(info["methods"])
        self.allowed = frozenset(info["allowed"]) & self.methods

    def _check_scope(self, data: Reply) -> None:
        if not isinstance(data, dict) or any(data.get(k) != v for k, v in self._scope.items()):
            raise AudatownError("STALE_PROJECT", "The response belongs to a different project or session.")

    def _call(self, method: str, *, change: bool = False, **params: Any) -> Reply:
        if method not in self.methods:
            raise AudatownError("UNSUPPORTED", f"This editor does not implement control.{method}.")
        if method not in self.allowed:
            raise AudatownError("FORBIDDEN", f"This session cannot use control.{method}.")
        return self._client._send("control." + method, {**self._scope, **params}, change=change)

    def snapshot(self, *, detail: bool = True) -> Reply:
        """A full revision snapshot, or a lightweight one with levels for monitoring."""
        if type(detail) is not bool:
            raise TypeError("detail must be a bool")
        state = self._call("snapshot", detail=detail)
        self._check_scope(state)
        return state

    def _guard(self, state: Reply, request_key: str | None = None) -> Reply:
        self._check_scope(state)
        if state.get("detail") is False:
            raise ValueError("Get a full snapshot before editing.")
        revision = state.get("revision")
        if not isinstance(revision, str) or not re.fullmatch(r"0|[1-9][0-9]{0,19}", revision):
            raise ValueError("Missing or invalid project revision.")
        return {
            "expectedRevision": revision,
            "requestKey": secrets.token_hex(16) if request_key is None else _key(request_key),
        }

    @staticmethod
    def resolve(state: Reply, key: str) -> Reply:
        """Resolve a saved external association by its persistent key, never by row or title."""
        _key(key)
        matches = [t for t in state["tracks"] if t["key"] == key]
        if len(matches) != 1:
            raise AudatownError("STALE_TRACK", "Missing or ambiguous track key. Rebind explicitly.")
        return matches[0]

    def _target(self, state: Reply, key: str) -> Reply:
        return {**self._guard(state), "trackId": self.resolve(state, key)["id"], "key": key}

    def bind(self, state: Reply, track_id: str, *, color: str | None = None) -> Reply:
        """Return the track key to store against the external application's own ID."""
        params = self._guard(state)
        rows = [t for t in state["tracks"] if t["id"] == track_id]
        if len(rows) != 1:
            raise AudatownError("STALE_TRACK", "Choose one track in the current snapshot.")
        if color is not None:
            params["color"] = _color(color)
        return self._call("bind", change=True, trackId=track_id, key=rows[0]["key"], **params)

    def set_color(self, state: Reply, key: str, color: str) -> Reply:
        return self._call("color", change=True, color=_color(color), **self._target(state, key))

    def mix(self, state: Reply, key: str, control: str, value: bool) -> Reply:
        if control not in ("mute", "solo") or type(value) is not bool:
            raise ValueError("Use mute or solo with a boolean value.")
        return self._call("mix", change=True, control=control, value=value, **self._target(state, key))

    def set_view(self, state: Reply, start: float, span: float) -> Reply:
        if (
            any(type(x) not in (float, int) or not math.isfinite(x) for x in (start, span))
            or start < 0
            or span < 1e-6
            or start + span > 1e9
        ):
            raise ValueError("Expected a finite nonnegative start and positive span in seconds.")
        return self._call("viewport", change=True, start=start, span=span, **self._guard(state))

    def preview_split(self, state: Reply, key: str, frames: Sequence[int]) -> Reply:
        """Preview 1-256 boundaries in track-rate sample frames from project zero."""
        if not 1 <= len(frames) <= 256:
            raise ValueError("Use 1 to 256 split points.")
        positions = [_frame(x) for x in frames]
        if any(a >= b for a, b in itertools.pairwise(frames)):
            raise ValueError("Use strictly increasing frames.")
        return self._call("previewSplit", frames=positions, **self._target(state, key))

    def apply_split(self, preview: Reply) -> Reply:
        """Commit this exact short-lived preview as one undoable history entry."""
        return self._call("applySplit", change=True, planId=_key(preview["planId"]), **self._guard(preview))

    def undo_split(self, applied: Reply) -> Reply:
        """Undo only the most recent matching split while its guard remains valid."""
        if applied.get("undone") is not False:
            raise ValueError("Use the response from apply_split.")
        return self._call("undoSplit", change=True, planId=_key(applied["planId"]), **self._guard(applied))

    def _transfer(
        self,
        state: Reply,
        source: Path | str,
        layout: Sequence[Reply | None],
        rate: int,
        frames: int,
        render: bool,
        output: Path | str | None,
        request_key: str | None,
    ) -> Reply:
        guard = self._guard(state, request_key)
        path = Path(source).resolve(strict=True)
        if (
            not path.is_file()
            or path.suffix.lower() not in (".caf", ".audio")
            or type(rate) is not int
            or rate < 1
            or not 1 <= len(layout) <= 128
        ):
            raise ValueError("Check the interleaved CAF source, sample rate and physical channel count.")
        params = {
            "caf": str(path),
            "rate": rate,
            "frames": _frame(frames),
            "layout": deepcopy(list(layout)),
        }
        used: set[str] = set()
        labels: set[str] = set()
        for row in params["layout"]:
            if row is None:
                continue  # Server verifies digital silence for every skipped physical slot.
            fields = {"label", "color", "key"} if render else {"label", "color"}
            if not isinstance(row, dict) or set(row) != fields:
                raise ValueError("Use label and color for import, plus the key for render.")
            row["color"] = _color(row["color"])
            label = row["label"]
            if not isinstance(label, str) or not label.strip() or label in labels:
                raise ValueError("Each physical channel needs a unique label.")
            labels.add(label)
            if render:
                track = self.resolve(state, row["key"])
                if not track["mono"] or row["key"] in used:
                    raise ValueError("Render needs distinct mono tracks.")
                if track["rate"] != rate or int(track["start"]) != 0 or int(track["end"]) != frames:
                    raise AudatownError("DURATION", "Track extent or rate differs from the original CAF.")
                used.add(row["key"])
                row["trackId"] = track["id"]
        if not labels:
            raise ValueError("Select at least one channel.")
        if not render:
            return self._call("import", change=True, **guard, **params)
        if "render" not in self.allowed:
            raise AudatownError("FORBIDDEN", "Rendering is not enabled.")
        if output is None:
            raise ValueError("Choose a destination directory.")
        folder = Path(output).resolve(strict=True) / (".audiocontrol-" + guard["requestKey"])
        folder.mkdir(exist_ok=False)
        try:
            job = self._call("render", change=True, folder=str(folder), **guard, **params)
        except AudatownError as exc:
            if exc.code != "RESULT_UNKNOWN":
                # Preserve any existing data. Only remove an empty directory we just created.
                with contextlib.suppress(OSError):
                    folder.rmdir()
            raise
        return {**job, "output": str(folder / "render.caf")}

    def import_caf(
        self,
        state: Reply,
        source: Path | str,
        layout: Sequence[Reply | None],
        *,
        rate: int,
        frames: int,
        request_key: str | None = None,
    ) -> Reply:
        """Start a CAF import. Each selected channel creates a new mono track."""
        return self._transfer(state, source, layout, rate, frames, False, None, request_key)

    def render_caf(
        self,
        state: Reply,
        source: Path | str,
        layout: Sequence[Reply | None],
        *,
        rate: int,
        frames: int,
        output: Path | str,
        request_key: str | None = None,
    ) -> Reply:
        """Start a CAF render into a new staging folder. Wait for job status done before use."""
        return self._transfer(state, source, layout, rate, frames, True, output, request_key)

    def job(self, job_id: str) -> Reply:
        return self._call("job", job=_key(job_id))

    def cancel(self, job_id: str) -> Reply:
        return self._call("cancel", change=True, job=_key(job_id))

    def save(self, state: Reply, destination: Path | str) -> Reply:
        """Save the current AUP4 or save as a new project file."""
        path = Path(destination).absolute()
        if path.suffix.lower() != ".aup4" or path.is_symlink() or not path.parent.is_dir():
            raise ValueError("Choose an AUP4 in an existing folder.")
        return self._call("save", change=True, path=str(path), **self._guard(state))
