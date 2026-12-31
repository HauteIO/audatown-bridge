# SPDX-License-Identifier: GPL-3.0-only
"""One spatial timeline, many display protocols. All sampling happens outside the editor."""

from __future__ import annotations

import math
from pathlib import Path

from audatown.adm_osc import AdmOsc
from audatown.omniphony import Omniphony
from audatown.spatial import SpatialScene


def arguments(serve):
    group = serve.add_argument_group("spatial metadata")
    group.add_argument(
        "--scene", type=Path, help="Compact .acscene or JSON object scene"
    )
    group.add_argument(
        "--bind",
        action="append",
        default=[],
        metavar="ID=KEY",
        help="Explicit persistent track key for an object ID. Repeat as needed.",
    )
    group.add_argument(
        "--preview-all",
        action="store_true",
        help="Also show objects that have no track assignment",
    )
    group.add_argument(
        "--repeat-scene",
        action="store_true",
        help="Repeat metadata within the editor timeline",
    )
    group.add_argument(
        "--scene-offset-ms",
        type=float,
        default=0,
        help="Metadata time minus editor time, in milliseconds",
    )
    group.add_argument(
        "--omniphony-to",
        metavar="127.0.0.1:PORT",
        help="Send object frames to Omniphony Studio in local --listen-only mode",
    )
    group.add_argument(
        "--adm-to",
        metavar="127.0.0.1:PORT",
        action="append",
        default=[],
        help="Send ADM-OSC XYZ and mute to a dedicated local viewer. Repeat for up to four viewers.",
    )
    group.add_argument(
        "--adm-first",
        type=int,
        help="Renumber ADM-OSC objects consecutively starting at this number",
    )


def load(args, services):
    if args.omniphony_to and args.hz < 2:
        raise ValueError(
            "Choose at least 2 Hz to keep the passive Studio scene active."
        )
    if args.adm_first is not None and not args.adm_to:
        raise ValueError("--adm-first requires --adm-to.")
    if not args.scene:
        if (
            args.bind
            or args.preview_all
            or args.repeat_scene
            or args.scene_offset_ms
            or args.adm_to
            or args.omniphony_to
        ):
            raise ValueError("These options require --scene with spatial metadata.")
        return None
    if not math.isfinite(args.scene_offset_ms) or abs(args.scene_offset_ms) > 86400000:
        raise ValueError("The scene offset must be within one day.")
    bindings = {}
    for pair in args.bind:
        uid, _, key = pair.partition("=")
        if not uid or not key or uid in bindings:
            raise ValueError("Use one --bind ID=KEY per object.")
        bindings[uid] = key
    scene = SpatialScene(args.scene, bindings=bindings, preview_all=args.preview_all)
    if scene.linked and services.get("control") != 1:
        scene.close()
        raise ValueError("Linked scenes require track controls version 1.")
    try:
        return Output(args, scene)
    except ValueError:
        scene.close()
        raise


class Output:
    def __init__(self, args, scene):
        self.scene = scene
        self.offset = round(args.scene_offset_ms * 1_000_000)
        self.repeat = args.repeat_scene
        self.sink = Omniphony() if args.omniphony_to else None
        self.adm = (
            AdmOsc([item.id for item in scene.tracks], first=args.adm_first)
            if args.adm_to
            else None
        )
        self.had_valid = False
        self.previous = None
        self.last_sent = 0
        self.sent = 0

    def info(self):
        return {
            "version": 1,
            "coordinates": "ADM",
            "rate": self.scene.rate,
            "durationSamples": str(self.scene.duration),
            "objects": len(self.scene.tracks),
            "matched": self.scene.matched,
            "linked": sum(bool(obj.key) for obj in self.scene.tracks),
            "previewAll": self.scene.preview_all,
            "offsetNs": str(self.offset),
            "admOsc": self.adm.mapping if self.adm else None,
            "repeat": self.repeat,
        }

    def project(self, data, frame):
        if frame.time_ns is None:
            data["scene"] = None
            if frame.quality == "offline" and self.had_valid:
                return self.clear()
            return ()
        data["scene"] = self.scene.frame(
            frame.time_ns + self.offset, repeat=self.repeat
        )
        first = not self.had_valid
        self.had_valid = True
        # Keep a stationary scene alive well inside Studio's 800 ms idle timeout.
        # Publish seeks, mix changes and fresh object sets immediately.
        now = int(data["monotonicNs"])
        if (
            not first
            and not data["discontinuity"]
            and frame.state != "playing"
            and now - self.last_sent < 250_000_000
            and self.previous == data["scene"]
        ):
            return ()
        self.previous, self.last_sent = data["scene"], now
        packets = []
        if self.sink:
            packets.extend(
                ("studio", packet)
                for packet in self.sink.packets(
                    data["scene"], reset=first or data["discontinuity"]
                )
            )
        if self.adm:
            packets.append(("adm", self.adm.packet(data["scene"])))
        self.sent += 1
        return packets

    def clear(self):
        self.had_valid = False
        self.previous = None
        packets = []
        if self.sink:
            packets.append(("studio", self.sink.clear()))
        if self.adm:
            packets.append(("adm", self.adm.clear()))
        return packets
