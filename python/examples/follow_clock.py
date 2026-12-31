# SPDX-License-Identifier: GPL-3.0-only
"""Follow project time. Optionally drive a synthetic XYZ scene with the same sample."""
from argparse import ArgumentParser
from pathlib import Path

from audatown import Clock, Scene, ScenePlayer


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--clock", help="Path to a local .ac.clock descriptor")
    parser.add_argument("--backend", choices=("auto", "python", "rust"), default="python")
    parser.add_argument("--seconds", type=float, default=10)
    parser.add_argument("--scene", action="store_true", help="Print sample object positions")
    args = parser.parse_args()
    player = None
    if args.scene:
        scene = Scene.load(Path(__file__).resolve().parents[1] / "ejemplos/escena.json")
        player = ScenePlayer(scene, repeat=True)
    with Clock(args.clock, backend=args.backend) as clock:
        print("Reader", clock.backend)
        # In a renderer, call clock.sample() once at the start of each frame.
        for frame in clock.frames(5, duration=args.seconds):
            pose = player.update(frame) if player else None
            if pose is not None:
                if pose.reset_trails:
                    print("Reset trails")
                points = [f"{obj.label} ({x:+.2f}, {y:+.2f}, {z:+.2f})"
                          for obj, (x, y, z) in zip(scene.objects, pose.points, strict=True)]
                print(f"{pose.frame.seconds:9.3f} s", *points, "held" if pose.held else "")
            elif frame.time_ns is not None:
                print(f"{frame.seconds:9.3f} s", frame.state, frame.quality)
            else:
                print(frame.quality)


if __name__ == "__main__":
    main()
