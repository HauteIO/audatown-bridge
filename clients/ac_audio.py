# SPDX-License-Identifier: GPL-3.0-only
"""Optional local audio tools. Never serialize audio, paths, session tokens or raw PCM handles."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

SCHEMA = "https://json-schema.org/draft/2020-12/schema"
ID = {"type": "string", "pattern": "^[1-9][0-9]{0,19}$"}
FRAME = {"type": "string", "pattern": "^(0|[1-9][0-9]{0,18})$"}
TRACK = {"type": "string", "pattern": "^t_[0-9]+$", "maxLength": 32}
KEY = {"type": "string", "pattern": "^([a-f0-9]{32})?$"}
TOKEN = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
SCOPE = {"sessionId": ID, "projectId": ID, "expectedRevision": FRAME}
WRITE = dict(**SCOPE, requestKey=TOKEN)
TARGET = {"trackId": TRACK, "key": KEY}
RANGE = dict(**TARGET, startFrame=FRAME, endFrame=FRAME)
SOURCE = {"sourceTrackId": TRACK, "sourceKey": KEY, "sourceStartFrame": FRAME}
PAIR = {**RANGE, **SOURCE}
BOOL = {"type": "boolean"}


def numeric(low, high, *, integer=False):
    return {"type": "integer" if integer else "number", "minimum": low, "maximum": high}


def obj(required, optional=None):
    return {
        "type": "object",
        "properties": {**required, **(optional or {})},
        "required": list(required),
        "additionalProperties": False,
    }


LAG = numeric(1, 960000, integer=True)
FADE = numeric(0, 960000, integer=True)
GAIN = numeric(-120, 60)
OPTIONS = {
    "silence": (RANGE, {}),
    "gain": ({**RANGE, "gainDb": GAIN}, {}),
    "fade": (RANGE, {"fadeInFrames": FADE, "fadeOutFrames": FADE}),
    "normalize": (RANGE, {"peakDbfs": numeric(-120, 0)}),
    "compressor": (
        RANGE,
        {
            "thresholdDb": numeric(-96, 0),
            "ratio": numeric(1, 100),
            "attackMs": numeric(0.01, 2000),
            "releaseMs": numeric(1, 10000),
            "makeupDb": numeric(-60, 36),
        },
    ),
    "replaceDialogue": (
        PAIR,
        {
            "matchLoudness": BOOL,
            "shiftFrames": numeric(-960000, 960000, integer=True),
            "crossfadeFrames": FADE,
        },
    ),
    "paste": (PAIR, {}),
    "mix": (TARGET, {"gainDb": numeric(-120, 12), "pan": numeric(-1, 1)}),
    "moveClip": (
        {
            **TARGET,
            "clipId": {"type": "string", "pattern": "^c_[0-9]+$", "maxLength": 32},
            "startFrame": FRAME,
        },
        {},
    ),
    "duplicateTrack": (TARGET, {}),
}
EDIT = {
    "oneOf": [
        obj({"kind": {"type": "string", "enum": [kind]}, **req}, opt)
        for kind, (req, opt) in OPTIONS.items()
    ]
}
CONFIRM = dict(**WRITE, planId=TOKEN, confirmed=BOOL)
INTERVAL = {**SCOPE, **RANGE}
TWO = {**SCOPE, **PAIR}
ANALYSIS = " Use a stopped project. Supply exact trackId and key from mix_get (empty only if unbound). Frames are decimal strings in the track rate, end exclusive."


def tool(name, doc, required, optional=None, *, write=False, plan=False):
    result = {"sessionId": ID, "projectId": ID, "revision": FRAME}
    if plan:
        result.update(
            planId=TOKEN,
            edits={"type": "array", "items": {"type": "object"}, "maxItems": 128},
        )
    data = {"type": "object", "properties": result, "required": list(result)}
    error = obj(
        {
            "code": {"type": "string"},
            "message": {"type": "string"},
            "retryable": BOOL,
            "operationId": {"type": ["string", "null"]},
        }
    )
    return {
        "name": "audatown_" + name,
        "description": doc,
        "inputSchema": {"$schema": SCHEMA, **obj(required, optional)},
        "outputSchema": {
            "$schema": SCHEMA,
            "type": "object",
            "oneOf": [
                obj({"ok": {"const": True}, "data": data}),
                obj({"ok": {"const": False}, "error": error}),
            ],
        },
        "annotations": {
            "readOnlyHint": not (write or plan),
            "openWorldHint": False,
            "destructiveHint": write,
            "idempotentHint": not (write or plan),
        },
    }


TOOLS = [
    tool(
        "analyze_audio",
        "Measure dry sample peaks, RMS, integrated LUFS and silence locally."
        + ANALYSIS,
        INTERVAL,
        {"thresholdDbfs": numeric(-150, 0), "minSilenceMs": numeric(10, 60000)},
    ),
    tool(
        "detect_dialogue",
        "Find local WebRTC voice activity candidates. Does not recognize language, words or speakers."
        + ANALYSIS,
        INTERVAL,
        {
            "mode": numeric(0, 3, integer=True),
            "minMs": numeric(20, 60000),
            "joinMs": numeric(0, 10000),
        },
    ),
    tool(
        "compare_tracks",
        "Compare dry levels and correlation of equal-length intervals. First track is the reference."
        + ANALYSIS,
        TWO,
        {"maxLagFrames": LAG, "envelope": BOOL},
    ),
    tool(
        "align_audio",
        "Suggest a frame shift for the source using correlation. Review ambiguous matches manually. No edit."
        + ANALYSIS,
        {**TWO, "maxLagFrames": LAG},
        {"envelope": BOOL},
    ),
    tool(
        "match_loudness",
        "Suggest a gain for the source to match target LUFS within a sample-peak ceiling. No edit."
        + ANALYSIS,
        TWO,
        {"ceilingDbfs": numeric(-36, 0), "maxGainDb": numeric(0, 60)},
    ),
    tool(
        "preview_edit",
        "Stage a batch of non-overlapping edits for five minutes without changing the project. "
        "Each paste or replaceDialogue reads exactly endFrame - startFrame frames from sourceStartFrame. "
        "Review the plan, peaks and timeline changes with the user before apply_edit."
        + ANALYSIS,
        {
            **WRITE,
            "edits": {"type": "array", "minItems": 1, "maxItems": 32, "items": EDIT},
        },
        plan=True,
    ),
    tool(
        "apply_edit",
        "Apply the unexpired, reviewed plan as one undo step. Only set confirmed=true after explicit user approval.",
        CONFIRM,
        write=True,
        plan=True,
    ),
    tool(
        "undo_edit",
        "Undo only the last unchanged applied plan. Use its resulting revision and a new requestKey. Requires explicit approval.",
        CONFIRM,
        write=True,
        plan=True,
    ),
]
NAMES = frozenset(t["name"] for t in TOOLS)


def installed():
    return all(
        importlib.util.find_spec(m)
        for m in ("numpy", "scipy", "webrtcvad", "pyloudnorm", "audatown")
    )


def _check_track(audio, state, args, *, source=False):
    key, track = ("sourceKey", "sourceTrackId") if source else ("key", "trackId")
    row = audio._target(state, args[track])
    if row["key"] != args[key] or row["id"] != args[track]:
        from audatown import AudatownError

        raise AudatownError(
            "STALE_TRACK", "Check the track ID and its key against the current mixer."
        )
    return row


def _bounds(row, args):
    start, end = int(args["startFrame"]), int(args["endFrame"])
    if not start < end <= int(row["end"]):
        raise ValueError("Check the track range and end frame.")
    if end - start > min(row["rate"] * 60, 3_000_000):
        raise ValueError(
            "Analyze up to 60 seconds or 3 million frames per call. Choose a smaller interval."
        )
    return start, end


def _regions(spans, start):
    return [
        {"startFrame": str(a + start), "endFrame": str(b + start)}
        for a, b in spans[:256]
    ]


def _measure(name, audio, state, args):
    row = _check_track(audio, state, args)
    start, end = _bounds(row, args)
    result = {k: args[k] for k in RANGE}
    block = audio.read_samples(row["id"], start, end, state=state)
    result["rate"] = block.rate
    if name == "analyze_audio":
        spans = block.silence_regions(
            threshold_dbfs=args.get("thresholdDbfs", -55),
            min_ms=args.get("minSilenceMs", 200),
        )
        result.update(
            block.analyze(), silence=_regions(spans, start), truncated=len(spans) > 256
        )
    elif name == "detect_dialogue":
        spans = block.detect_dialogue(
            mode=args.get("mode", 2),
            min_ms=args.get("minMs", 100),
            join_ms=args.get("joinMs", 160),
        )
        result.update(
            candidates=_regions(spans, start),
            truncated=len(spans) > 256,
            detector="WebRTC VAD",
        )
    else:
        donor = _check_track(audio, state, args, source=True)
        at = int(args["sourceStartFrame"])
        source = audio.read_samples(donor["id"], at, at + block.frames, state=state)
        if source.rate != block.rate or source.channels != block.channels:
            raise ValueError("Choose matching rates and channel layouts.")
        result.update({k: args[k] for k in SOURCE})
        if name == "match_loudness":
            _, measures = source.match_loudness(
                block,
                ceiling_dbfs=args.get("ceilingDbfs", -1.0),
                max_gain_db=args.get("maxGainDb", 18),
            )
            result.update(measures)
        else:
            result.update(
                block.compare(
                    source,
                    max_lag=args.get(
                        "maxLagFrames", min(block.rate, block.frames // 2)
                    ),
                    envelope=args.get("envelope", False),
                )
            )
            if name == "compare_tracks":
                result.update(reference=block.analyze(), source=source.analyze())
    return result


def _stage(audio, state, tx, item):
    row = _check_track(audio, state, item)
    track, kind = row["id"], item["kind"]
    if kind == "duplicateTrack":
        tx.duplicate_track(track)
    elif kind == "mix":
        tx.mix(track, gain_db=item.get("gainDb"), pan=item.get("pan"))
    elif kind == "moveClip":
        tx.move_clip(track, item["clipId"], int(item["startFrame"]))
    else:
        start, end = _bounds(row, item)
        if kind == "silence":
            tx.silence(track, start, end)
        elif kind == "gain":
            tx.gain(track, start, end, item["gainDb"])
        elif kind == "normalize":
            tx.normalize(track, start, end, item.get("peakDbfs", -1.0))
        elif kind == "fade":
            left, right = item.get("fadeInFrames", 0), item.get("fadeOutFrames", 0)
            if not (left or right):
                raise ValueError("Specify a fade length.")
            tx.fade(track, start, end, fade_in=left, fade_out=right)
        elif kind == "compressor":
            tx.compressor(
                track,
                start,
                end,
                threshold_db=item.get("thresholdDb", -18),
                ratio=item.get("ratio", 3),
                attack_ms=item.get("attackMs", 8),
                release_ms=item.get("releaseMs", 120),
                makeup_db=item.get("makeupDb", 0),
            )
        elif kind in ("replaceDialogue", "paste"):
            donor = _check_track(audio, state, item, source=True)
            at = int(item["sourceStartFrame"])
            if kind == "paste":
                tx.paste(track, start, tx.copy(donor["id"], at, at + end - start))
            else:
                return tx.replace_dialogue(
                    track,
                    start,
                    end,
                    donor["id"],
                    at,
                    shift=item.get("shiftFrames", 0),
                    match=item.get("matchLoudness", True),
                    crossfade=item.get("crossfadeFrames", 0),
                )
        else:
            raise ValueError("Unknown editing operation.")
    return {}


def run(path, name, args):
    """Called only after catalog, schema and opt-in checks by the stdio server."""
    from audatown import Audatown, AudatownError

    def error(code, message):
        return {
            "ok": False,
            "error": {
                "code": code,
                "message": message,
                "retryable": False,
                "operationId": None,
            },
        }

    name = name.removeprefix("audatown_")
    try:
        client = Audatown(path, timeout=20)
        audio = client.audio()
        if args["sessionId"] != audio.scope["sessionId"]:
            return error("STALE_SESSION", "Open the intended editor session.")
        if args["projectId"] != audio.scope["projectId"]:
            return error("STALE_PROJECT", "Check the current project.")
        state = audio.snapshot()
        if args["expectedRevision"] != state["revision"]:
            return error(
                "STALE_REVISION", "The project changed. Review it before proceeding."
            )
        scope = dict(**audio.scope, revision=state["revision"])
        if name in ("apply_edit", "undo_edit"):
            if args["confirmed"] is not True:
                return error(
                    "CONFIRMATION_REQUIRED", "Review the plan with the user first."
                )
            action = audio.apply if name == "apply_edit" else audio.undo
            result = action(
                dict(**scope, planId=args["planId"]), request_key=args["requestKey"]
            )
        elif name == "preview_edit":
            with audio.transaction(state) as tx:
                details = []
                for item in args["edits"]:
                    extra = _stage(audio, state, tx, item)
                    details.append({"edit": item, "measurements": extra})
                result = tx.preview(request_key=args["requestKey"])
                result["review"] = details
        else:
            result = {**scope, **_measure(name, audio, state, args)}
        return {"ok": True, "data": result}
    except AudatownError as exc:
        # Keep local paths and diagnostics out of the model's response.
        return error(
            exc.code,
            "Check the current editor state and the selected interval. Never retry a write automatically.",
        )
    except (ValueError, TypeError, IndexError, KeyError, OverflowError):
        return error(
            "BAD_REQUEST",
            "Check the track, range, sample format, level and edit parameters.",
        )
    except (OSError, ImportError, RuntimeError):
        return error(
            "AUDIO_UNAVAILABLE", "Check the local audio dependencies and session."
        )
