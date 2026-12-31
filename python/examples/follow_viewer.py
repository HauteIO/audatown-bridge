# SPDX-License-Identifier: GPL-3.0-only
"""Subscribe to a running relay. Requires audatown-control[viewer]."""

import argparse
import asyncio
import getpass

from audatown import Viewer


async def follow(url: str):
    key = getpass.getpass("Temporary viewer key: ")
    async with Viewer.connect(url, key) as viewer:
        await viewer.subscribe(clock=True)
        for _ in range(600):
            frame = await asyncio.wait_for(viewer.next_frame(), 5)
            if frame["positionNs"] is None:
                continue
            objects = (frame.get("scene") or {}).get("objects", [])
            print(frame["timecode"], frame["quality"], len(objects), "objects", end="\r", flush=True)
        print()
        print(await viewer.diagnostics())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default="ws://127.0.0.1:8765/")
    asyncio.run(follow(parser.parse_args().url))
