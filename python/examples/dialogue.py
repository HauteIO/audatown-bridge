# SPDX-License-Identifier: GPL-3.0-only
"""Preview a fixed-length replacement from an explicitly identified donor track. Never save automatically."""

import argparse
import json

from audatown import Audatown


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="Target track ID or persistent key")
    parser.add_argument("source", help="Donor track ID or persistent key")
    parser.add_argument("start", type=int, help="Absolute destination sample")
    parser.add_argument("end", type=int, help="Exclusive destination sample")
    parser.add_argument("source_start", type=int, help="Absolute sample in the donor track")
    parser.add_argument("--instance", default="default")
    parser.add_argument("--crossfade", type=int, default=0, help="Fade length on each side in samples")
    parser.add_argument(
        "--shift", type=int, default=0, help="Signed delay of the donor inside the target range"
    )
    parser.add_argument("--keep-level", action="store_true", help="Skip integrated loudness matching")
    parser.add_argument(
        "--interactive", action="store_true", help="Offer to apply and then undo the reviewed edit"
    )
    args = parser.parse_args()
    client = Audatown.for_instance(args.instance)
    audio = client.audio()
    state = audio.snapshot()
    with audio.transaction(state) as tx:
        details = tx.replace_dialogue(
            args.target,
            args.start,
            args.end,
            args.source,
            args.source_start,
            match=not args.keep_level,
            crossfade=args.crossfade,
            shift=args.shift,
        )
        plan = tx.preview()
    print(json.dumps({"project": state["project"], "measurements": details, "plan": plan}, indent=2))
    applied = False
    try:
        if not args.interactive or input("Type APPLY to accept this plan: ") != "APPLY":
            print("No changes.")
            return
        applied = True  # Never retry automatically after dispatch.
        change = audio.apply(plan)
        print(json.dumps(change, indent=2))
        if input("Type UNDO to revert that single step: ") == "UNDO":
            print(audio.undo(change)["status"])
    finally:
        if not applied:
            audio.discard(plan)


if __name__ == "__main__":
    main()
