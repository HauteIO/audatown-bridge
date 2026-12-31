# SPDX-License-Identifier: GPL-3.0-only
"""Read project information without changing the open project."""
from argparse import ArgumentParser

from audatown import Audatown, AudatownError, from_ns


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--session", help="Path to a local .ac descriptor")
    project = Audatown(parser.parse_args().session)
    info = project.session()
    print("Granted", ", ".join(info["grants"]))
    if not info.get("projectId"):
        print("Open a project in the first Audatown window.")
        return
    print("Duration", from_ns(info["durationNs"]), "s")
    for track in project.tracks():
        print(track["trackId"], track["name"])
        for clip in project.clips(track["trackId"]):
            start, end = from_ns(clip["startNs"]), from_ns(clip["endNs"])
            print(f"  {start:9.3f} to {end:9.3f} s   {clip['title']}")


if __name__ == "__main__":
    try:
        main()
    except AudatownError as error:
        raise SystemExit(str(error)) from None
