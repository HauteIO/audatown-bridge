# SPDX-License-Identifier: GPL-3.0-only
"""AudioControl 0.4. Explicit PCM access, reviewed plans and targeted undo."""

from __future__ import annotations

import contextlib
import ctypes
import math
import secrets
from collections.abc import Iterator
from copy import deepcopy
from typing import TYPE_CHECKING, Any

import numpy as np

from .controls import _key
from .dsp import AudioBlock, _frames, _number
from .errors import AudatownError

if TYPE_CHECKING:
    from .client import Audatown

Reply = dict[str, Any]


def _transfer(
    desc: Reply, row: Reply, start: int, count: int, revision: str, upload: np.ndarray | None = None
) -> AudioBlock | None:
    from . import _win

    channels = row["channels"]
    size = channels * count * 4
    name = "Local\\AudioControl-PCM-" + _key(desc["buffer"])
    if (
        desc["mapping"] != name
        or desc["bytes"] != size
        or desc["format"] != "f32le-planar"
        or desc["channels"] != channels
        or desc["frames"] != count
        or desc["start"] != str(start)
        or desc["rate"] != row["rate"]
        or desc["revision"] != revision
        or not 1 <= size <= 8 << 20
    ):
        raise AudatownError("PROTOCOL", "The PCM descriptor does not match the requested block.")
    flags = 4 if upload is None else 2
    handle = _win.openmap(flags, False, name)
    if not handle:
        raise AudatownError("TRANSFER", "The local PCM buffer is unavailable.")
    try:
        ptr = _win.mapview(handle, flags, 0, 0, size)
        if not ptr:
            raise AudatownError("TRANSFER", "The PCM mapping is smaller than required or expired.")
        try:
            if upload is not None:
                data = np.ascontiguousarray(upload, dtype="<f4")
                if data.shape != (channels, count) or data.nbytes != size:
                    raise ValueError("Unexpected PCM layout.")
                ctypes.memmove(ptr, data.ctypes.data, size)
                return None
            memory = (ctypes.c_float * (count * channels)).from_address(ptr)
            return AudioBlock(row["rate"], np.ctypeslib.as_array(memory).reshape(channels, count))
        finally:
            _win.unmap(ptr)
    finally:
        _win.close(handle)


class AudioSession:
    """One authorized project. No retry on a lost reply. Samples never enter JSON."""

    def __init__(self, client: Audatown):
        self.client = client
        self.scope = client._context(client.session())
        caps = client._send("audio.capabilities", self.scope)
        self._scope(caps)
        if caps.get("version") != 1 or caps.get("format") != "f32le-planar":
            raise AudatownError("UNSUPPORTED", "Requires AudioControl PCM version 1.")
        self.capabilities = caps
        self.allowed = frozenset(caps["allowed"]) & frozenset(caps["methods"])
        self.max_frames = min(1 << 20, _frames(caps["maxFrames"], 1))
        self.max_bytes = min(64 << 20, _frames(caps["maxBytes"], 1))
        self.max_edits = min(128, _frames(caps["maxEdits"], 1))

    def _scope(self, item: Reply) -> None:
        if not isinstance(item, dict) or any(item.get(k) != v for k, v in self.scope.items()):
            raise AudatownError("STALE_PROJECT", "Expected the same session and project.")

    def _call(self, method: str, *, change: bool = False, **args: Any) -> Reply:
        if method not in self.allowed:
            raise AudatownError("FORBIDDEN", "Se necesita el permiso Edición y PCM.")
        return self.client._send("audio." + method, {**self.scope, **args}, change=change)

    def snapshot(self) -> Reply:
        state = self.client._send("control.snapshot", {**self.scope, "detail": True})
        self._scope(state)
        if not state["detail"] or state["state"] != "stopped":
            raise AudatownError("STATE_MISMATCH", "Stop playback before reading or editing PCM.")
        return state

    def _target(self, state: Reply, track: str) -> Reply:
        self._scope(state)
        if not state.get("detail") or not isinstance(track, str) or not track:
            raise ValueError(
                "Supply the exact track ID or a nonempty persistent key and a detailed snapshot."
            )
        matches = [t for t in state["tracks"] if track in (t["id"], t["key"])]
        if len(matches) != 1:
            raise AudatownError("STALE_TRACK", "Missing or ambiguous track.")
        t = matches[0]
        if t.get("channels") not in (1, 2) or type(t["rate"]) is not int or t["rate"] <= 0:
            raise AudatownError("TRACK_TYPE", "Expected a mono or stereo wave track.")
        return t

    def _buffer(self, method: str, state: Reply, row: Reply, start: int, count: int) -> Reply:
        return self._call(
            method,
            trackId=row["id"],
            key=row["key"],
            expectedRevision=state["revision"],
            start=str(start),
            frames=count,
        )

    def _release(self, token: str) -> None:
        with contextlib.suppress(AudatownError):
            self._call("release", buffer=token)

    def iter_samples(
        self,
        track: str,
        start: int,
        end: int,
        *,
        state: Reply | None = None,
        block_frames: int | None = None,
    ) -> Iterator[tuple[int, AudioBlock]]:
        """Stream a large range with one pinned revision and bounded memory."""
        state = self.snapshot() if state is None else state
        row = self._target(state, track)
        block = self.max_frames if block_frames is None else _frames(block_frames, 1)
        if _frames(start) >= _frames(end) or end > int(row["end"]) or block > self.max_frames:
            raise ValueError("Expected a nonempty interval within the track and a valid block size.")
        for at in range(start, end, block):
            count = min(block, end - at)
            desc = self._buffer("read", state, row, at, count)
            try:
                data = _transfer(desc, row, at, count, state["revision"])
            finally:
                self._release(desc["buffer"])
            if data is None:
                raise AudatownError("TRANSFER", "No audio data.")
            yield at, data

    def read_samples(self, track: str, start: int, end: int, *, state: Reply | None = None) -> AudioBlock:
        state = self.snapshot() if state is None else state
        row = self._target(state, track)
        if (_frames(end) - _frames(start)) * row["channels"] * 4 > self.max_bytes:
            raise ValueError("Use iter_samples() for ranges larger than the local block budget.")
        blocks = [data for _, data in self.iter_samples(track, start, end, state=state)]
        if len(blocks) == 1:
            return blocks[0]
        return AudioBlock(row["rate"], np.concatenate([b.data for b in blocks], axis=1))

    def transaction(self, state: Reply | None = None) -> Transaction:
        return Transaction(self, self.snapshot() if state is None else state)

    def _commit(self, method: str, plan: Reply, request_key: str | None) -> Reply:
        self._scope(plan)
        key = secrets.token_hex(16) if request_key is None else _key(request_key)
        reply = self._call(
            method,
            planId=_key(plan["planId"]),
            expectedRevision=plan["revision"],
            requestKey=key,
            change=True,
        )
        return {**self.scope, **reply}

    def apply(self, preview: Reply, *, request_key: str | None = None) -> Reply:
        """Apply exactly the plan reviewed by this user. One native undo state."""
        return self._commit("apply", preview, request_key)

    def undo(self, applied: Reply, *, request_key: str | None = None) -> Reply:
        """Undo only the most recent unchanged AudioControl batch, never an arbitrary user edit."""
        return self._commit("undo", applied, request_key)

    def discard(self, preview: Reply) -> bool:
        self._scope(preview)
        return self._call("discard", planId=_key(preview["planId"]))["released"]


class Transaction:
    """Stage local changes. Exiting a with block never applies an edit automatically."""

    def __init__(self, audio: AudioSession, state: Reply):
        self.audio = audio
        audio._scope(state)
        self.state = deepcopy(state)
        self._edits: list[tuple[Reply, AudioBlock | None]] = []
        self._bytes = 0
        self._count = 0
        self._closed = False

    def __enter__(self) -> Transaction:
        self._open()
        return self

    def __exit__(self, *_: object) -> None:
        self._closed = True
        self._edits.clear()

    def _open(self) -> None:
        if self._closed:
            raise RuntimeError("Start a new transaction for a new preview.")

    def _add(self, kind: str, track: str, block: AudioBlock | None = None, **args: Any) -> Transaction:
        self._open()
        row = self.audio._target(self.state, track)
        size = block.data.nbytes if block else 0
        count = math.ceil(block.frames / self.audio.max_frames) if block else 1
        if self._bytes + size > self.audio.max_bytes or self._count + count > self.audio.max_edits:
            raise ValueError("This edit exceeds the session budget. Use smaller batches.")
        self._bytes += size
        self._count += count
        self._edits.append(({"kind": kind, "trackId": row["id"], "key": row["key"], **args}, block))
        return self

    def copy(self, track: str, start: int, end: int) -> AudioBlock:
        self._open()
        return self.audio.read_samples(track, start, end, state=self.state)

    def cut(self, track: str, start: int, end: int) -> AudioBlock:
        """Return a local copy and stage silence. No ripple and no system clipboard."""
        samples = self.copy(track, start, end)
        self.silence(track, start, end)
        return samples

    def replace(self, track: str, start: int, block: AudioBlock) -> Transaction:
        row = self.audio._target(self.state, track)
        if block.rate != row["rate"] or block.channels != row["channels"]:
            raise ValueError("Resample or map channels explicitly before replacing audio.")
        if _frames(start) + block.frames > int(row["end"]):
            raise ValueError("Replacement would extend the track.")
        return self._add("replace", track, block, start=start)

    def paste(self, track: str, start: int, block: AudioBlock) -> Transaction:
        """Overwrite exactly block.frames samples, preserving project timing."""
        return self.replace(track, start, block)

    def silence(self, track: str, start: int, end: int) -> Transaction:
        row = self.audio._target(self.state, track)
        length = _frames(end) - _frames(start)
        if not length > 0 or length * row["channels"] * 4 > self.audio.max_bytes - self._bytes:
            raise ValueError("Invalid or oversized silence interval.")
        return self.replace(
            track, start, AudioBlock(row["rate"], np.zeros((row["channels"], length), dtype="f4"))
        )

    def gain(self, track: str, start: int, end: int, db: float) -> Transaction:
        return self.replace(track, start, self.copy(track, start, end).gain(db))

    def fade(self, track: str, start: int, end: int, *, fade_in: int = 0, fade_out: int = 0) -> Transaction:
        return self.replace(
            track, start, self.copy(track, start, end).fade(fade_in=fade_in, fade_out=fade_out)
        )

    def normalize(self, track: str, start: int, end: int, peak_dbfs: float = -1.0) -> Transaction:
        return self.replace(track, start, self.copy(track, start, end).normalize(peak_dbfs))

    def compressor(self, track: str, start: int, end: int, **params: float) -> Transaction:
        return self.replace(track, start, self.copy(track, start, end).compressor(**params))

    def move_clip(self, track: str, clip_id: str, start: int) -> Transaction:
        row = self.audio._target(self.state, track)
        if not any(c["id"] == clip_id for c in row["clips"]):
            raise ValueError("Unknown clip on this track.")
        return self._add("moveClip", track, clipId=clip_id, start=str(_frames(start)))

    def duplicate_track(self, track: str) -> Transaction:
        return self._add("duplicateTrack", track)

    def mix(self, track: str, *, gain_db: float | None = None, pan: float | None = None) -> Transaction:
        """Set the editor's fader and/or pan. Range -1 (left) to 1 (right)."""
        if gain_db is None and pan is None:
            raise ValueError("Supply gain_db or pan.")
        row = self.audio._target(self.state, track)
        volume = row["volume"] if gain_db is None else 10 ** (_number(gain_db, -120, 12) / 20)
        return self._add(
            "mix", track, volume=volume, pan=row["pan"] if pan is None else _number(pan, -1, 1)
        )

    def replace_dialogue(
        self,
        track: str,
        start: int,
        end: int,
        source: str,
        source_start: int,
        *,
        match: bool = True,
        crossfade: int = 0,
        shift: int = 0,
    ) -> dict[str, Any]:
        """Replace an explicitly paired cue. Both tracks must share rate and channel layout."""
        if not isinstance(match, bool):
            raise TypeError("match must be a bool")
        reference = self.copy(track, start, end)
        donor = self.copy(source, source_start, source_start + reference.frames)
        if donor.rate != reference.rate or donor.channels != reference.channels:
            raise ValueError("Both cues must share the same channel layout and sample rate.")
        donor = donor.shift(shift)
        report: dict[str, Any] = {"frames": reference.frames, "shiftFrames": shift, "crossfade": crossfade}
        if match:
            donor, details = donor.match_loudness(reference)
            report.update(details)
        if _frames(crossfade):
            weights = (
                AudioBlock(donor.rate, np.ones(donor.frames, dtype="f4"))
                .fade(fade_in=crossfade, fade_out=crossfade)
                .data
            )
            donor = AudioBlock(donor.rate, reference.data * (1 - weights) + donor.data * weights)
        self.replace(track, start, donor)
        return report

    def preview(self, *, request_key: str | None = None) -> Reply:
        self._open()
        if not self._edits:
            raise ValueError("No edits to preview.")
        key = secrets.token_hex(16) if request_key is None else _key(request_key)
        self._closed = True
        transfers: list[str] = []
        edits: list[Reply] = []
        revision = self.state["revision"]
        try:
            for args, block in self._edits:
                if block is None:
                    edits.append(args)
                    continue
                row = self.audio._target(self.state, args["trackId"])
                params = args.copy()
                start = params.pop("start")
                for offset in range(0, block.frames, self.audio.max_frames):
                    count = min(self.audio.max_frames, block.frames - offset)
                    desc = self.audio._buffer("allocate", self.state, row, start + offset, count)
                    transfers.append(desc["buffer"])
                    _transfer(
                        desc, row, start + offset, count, revision, block.data[:, offset : offset + count]
                    )
                    edits.append({**params, "buffer": desc["buffer"]})
            result = self.audio._call("preview", expectedRevision=revision, requestKey=key, edits=edits)
            self.audio._scope(result)
            transfers.clear()  # Successful preview consumes the uploads inside the editor.
            return result
        finally:
            self._edits.clear()
            for token in transfers:
                self.audio._release(token)
