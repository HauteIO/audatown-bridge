# SPDX-License-Identifier: GPL-3.0-only
"""Live editor integration. All source signals and session files are created by this test."""

import argparse
import contextlib
import ctypes
import secrets
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]
from audatown import Audatown, AudatownError
from audatown import _win
from audatown.audio import AudioBlock
from isolated import editor


@contextlib.contextmanager
def rejected(*codes):
    try:
        yield
    except AudatownError as error:
        if error.code not in codes:
            raise
    else:
        raise AssertionError(f"Expected {codes}")


def permissions(path):
    client = Audatown(path)
    audio = client.audio()
    assert not audio.allowed
    with rejected("FORBIDDEN"):
        client._send("audio.read", audio.scope)
    for method in ("allocate", "apply", "undo", "preview", "discard", "release"):
        with rejected("FORBIDDEN"):
            client._send("audio." + method, audio.scope)
    print("Existing edit grant does not allow PCM", flush=True)


def review_is_immutable(audio, key):
    # Hold a writable client view while the editor reviews the upload. A delayed
    # producer cannot silently substitute a different block after preview.
    state = audio.snapshot()
    track = audio._target(state, key)
    desc = audio._buffer("allocate", state, track, 0, 256)
    handle = _win.openmap(2, False, desc["mapping"])
    assert handle
    try:
        ptr = _win.mapview(handle, 2, 0, 0, desc["bytes"])
        assert ptr
        try:
            values = np.ctypeslib.as_array((ctypes.c_float * (desc["bytes"] // 4)).from_address(ptr))
            values.fill(0.125)
            intent = dict(kind="replace", trackId=track["id"], key=key, buffer=desc["buffer"])
            plan = audio._call("preview", expectedRevision=state["revision"],
                               requestKey=secrets.token_hex(16), edits=[intent])
            assert plan["edits"][0]["peak"] == 0.125
            values.fill(0.75)
            del values
            change = audio.apply(plan)
            assert np.all(audio.read_samples(key, 0, 256).data == 0.125)
            audio.undo(change)
            assert not audio.read_samples(key, 0, 256).data.any()
        finally:
            _win.unmap(ptr)
    finally:
        _win.close(handle)
        audio._release(desc["buffer"])
    print("Upload changed after preview. Only the reviewed samples were applied.", flush=True)


def exercise(path, channels, hz):
    client = Audatown(path, timeout=16)
    assert client.capabilities()["services"]["audio"] == 1
    api, audio = client.controls(), client.audio()
    assert audio.allowed == set(audio.capabilities["methods"])
    cursor = client.timeline_events()["cursor"]
    state = api.snapshot()
    track = state["tracks"][0]
    assert not track["key"] and track["channels"] == channels
    tid = track["id"]
    key = api.bind(state, tid, color="#3399FF")["key"]
    state = audio.snapshot()
    assert state["tracks"][0]["key"] == key
    first = client.timeline_events(cursor)
    assert not first["reset"] and any(e["type"] == "track.changed" for e in first["items"])
    cursor = first["cursor"]

    count = 2 * hz
    src = AudioBlock(hz, np.random.default_rng(42).uniform(-0.2, 0.2, (channels, count)))
    original = audio.read_samples(key, 0, count)
    assert not original.data.any()
    with audio.transaction(state) as tx:
        tx.replace(tid, 0, src)
        tx.replace(key, count, src.gain(-8))
        preview = tx.preview()
    assert len(preview["edits"]) == 2 and preview["undoSteps"] == 1
    assert not audio.read_samples(tid, 0, count).data.any()
    applied = audio.apply(preview)
    assert int(applied["history"]) == int(state["history"]) + 1
    np.testing.assert_array_equal(audio.read_samples(key, 0, count).data, src.data)
    np.testing.assert_array_equal(audio.read_samples(tid, count, count * 2).data, src.gain(-8).data)
    assert not audio.read_samples(tid, count * 2, count * 2 + 1).data.any()
    with rejected("STALE_REVISION", "STALE_PLAN"):
        audio.apply(preview)
    event = client.timeline_events(cursor, limit=1)
    assert len(event["items"]) == 1 and event["items"][0]["type"] == "audio.replaced"
    assert event["cursor"] != event["head"]
    reverted = audio.undo(applied)
    assert reverted["history"] == state["history"]
    assert not audio.read_samples(tid, 0, count * 2).data.any()
    with rejected("STALE_REVISION", "STALE_PLAN"):
        audio.undo(applied)

    # Guard against overlapping ranges, a duplicate request key, stale previews and pre-filled views.
    with rejected("CONFLICT"), audio.transaction() as tx:
        tx.replace(key, 1, src).replace(key, 2, src).preview()
    with rejected("INVALID_PCM"), audio.transaction() as tx:
        tx.replace(key, 0, AudioBlock(hz, np.full((channels, 32), 20))).preview()
    assert not audio.read_samples(tid, 0, count * 2).data.any()
    row = audio.snapshot()
    order = secrets.token_hex(16)
    cancelled = audio.transaction(row).silence(key, 0, 100).preview(request_key=order)
    assert audio.discard(cancelled)
    with rejected("KEY_REUSED"):
        audio.transaction(row).silence(key, 0, 100).preview(request_key=order)
    with rejected("STALE_PLAN"):
        audio.apply(cancelled)
    stale = audio.transaction().silence(tid, 0, 32).preview()
    stage = audio.transaction().replace(key, 0, src).mix(tid, gain_db=-6, pan=-0.5).preview()
    mixed = audio.apply(stage)
    result = audio.snapshot()["tracks"][0]
    assert abs(result["volume"] - 10 ** -0.3) < 1e-5 and result["pan"] == -0.5
    with rejected("STALE_REVISION", "STALE_PLAN"):
        audio.apply(stale)
    duplicated = audio.apply(audio.transaction().duplicate_track(key).preview())
    copy = duplicated["edits"][0]["newKey"]
    assert key != copy and len(audio.snapshot()["tracks"]) == 2
    with rejected("STALE_PLAN", "STALE_REVISION"):
        audio.undo(mixed)
    np.testing.assert_array_equal(audio.read_samples(copy, 0, count).data, src.data)
    with audio.transaction() as tx:
        data = tx.cut(key, 0, count)
        tx.paste(copy, count, data.gain(-6))
        changed = audio.apply(tx.preview())
    assert not audio.read_samples(tid, 0, count).data.any()
    np.testing.assert_array_equal(audio.read_samples(copy, count, count * 2).data, src.gain(-6).data)
    audio.undo(changed)
    np.testing.assert_array_equal(audio.read_samples(tid, 0, count).data, src.data)
    assert not audio.read_samples(copy, count, count * 2).data.any()

    with audio.transaction() as tx:
        details = tx.replace_dialogue(key, 0, count, copy, 0, crossfade=240)
        assert abs(details["gainDb"]) < 1e-4
        cue = audio.apply(tx.preview())
    assert audio.snapshot()["tracks"][0]["end"] == str(45 * hz)
    audio.undo(cue)
    track = audio.snapshot()["tracks"][0]
    move = audio.transaction().move_clip(track["id"], track["clips"][0]["id"], hz)
    moved = audio.apply(move.preview())
    assert moved["edits"][0]["timelineChanged"]
    assert audio.snapshot()["tracks"][0]["start"] == str(hz)
    with rejected("GAP_OR_OVERLAP"), audio.transaction() as tx:
        tx.silence(tid, 0, 100).preview()
    audio.undo(moved)
    assert audio.snapshot()["tracks"][0]["start"] == "0"
    # Run on a fresh silent region, preserving the earlier reference cue.
    clear = audio.apply(audio.transaction().silence(tid, 0, 256).preview())
    assert clear["status"] == "applied"
    review_is_immutable(audio, key)
    start = time.perf_counter()
    large = audio.read_samples(key, 0, 24 * hz)
    elapsed = time.perf_counter() - start
    assert large.frames == 24 * hz
    multi = audio.transaction().replace(copy, 0, large).preview()
    assert len(multi["edits"]) >= 2
    audio.undo(audio.apply(multi))
    print(f"PCM {channels}ch @ {hz}: {large.data.nbytes} bytes in {elapsed:.3f}s. "
          "Read, replace, batch, preview, discard, duplicate, move, mixer, undo, events and guards passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--plugins", type=Path, required=True)
    parser.add_argument("--case", choices=["all", "mono", "stereo", "denied"], default="all")
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    for name, channels, hz in [("mono", 1, 48000), ("stereo", 2, 44100), ("denied", 1, 48000)]:
        if args.case not in ("all", name):
            continue
        level = "edit" if name == "denied" else "audio"
        with editor(args.app, args.folder / name, args.plugins, level, channels, hz) as session:
            if name == "denied":
                permissions(session)
            else:
                exercise(session, channels, hz)
