# SPDX-License-Identifier: GPL-3.0-only
"""Observe the local event history, starting with the next change."""
from argparse import ArgumentParser

from audatown import Audatown, AudatownError


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--session", help="Path to a local .ac descriptor")
    parser.add_argument("--seconds", type=float, default=30)
    args = parser.parse_args()
    client = Audatown(args.session)
    after = client.events()["next"]
    print("Watching the current session")
    for batch in client.watch(after=after, duration=args.seconds, interval=0.25):
        if batch["gap"]:
            print("History gap. Current revision", client.session()["revision"])
            continue
        for event in batch["items"]:
            print(event["id"], event["type"], event["state"], event["revision"])


if __name__ == "__main__":
    try:
        main()
    except AudatownError as error:
        raise SystemExit(str(error)) from None
