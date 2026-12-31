# SPDX-License-Identifier: GPL-3.0-only
"""Inspect transport. An explicit action changes playback in the selected session."""
from argparse import ArgumentParser

from audatown import Audatown, AudatownError


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--session", help="Path to a local .ac descriptor")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--play", metavar="SECONDS", help="Start playing at this time")
    actions.add_argument("--stop", action="store_true", help="Stop playback")
    args = parser.parse_args()
    client = Audatown(args.session)
    if args.play is not None:
        print("Play operation", client.play(args.play)["operationId"])
    elif args.stop:
        print("Stop operation", client.stop()["operationId"])
    print(client.transport())


if __name__ == "__main__":
    try:
        main()
    except AudatownError as error:
        raise SystemExit(str(error)) from None
