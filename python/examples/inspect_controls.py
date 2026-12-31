# SPDX-License-Identifier: GPL-3.0-only
"""Read only. Display negotiated services and identities for an external client."""
import argparse
from pathlib import Path

from audatown import Audatown, AudatownError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path)
    try:
        controls = Audatown(parser.parse_args().session).controls()
        print("Allowed", ", ".join(sorted(controls.allowed)))
        state = controls.snapshot()
        for row in state["tracks"]:
            print(row["id"], row["name"], row["key"] or "(unbound)", row["mute"], row["solo"])
    except AudatownError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
