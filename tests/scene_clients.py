# SPDX-License-Identifier: GPL-3.0-only
"""Compare positions from actual JS and C# clients and OSC against an independent timestamp."""

import argparse
import concurrent.futures
import json
import math
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]
from audatown import Audatown
from audatown.spatial import SpatialScene
from isolated import editor


def decode(bundle):
    assert bundle[:16] == b"#bundle\0" + struct.pack(">Q", 1)
    data = memoryview(bundle)[16:]
    formats = {"i": ">i", "h": ">q", "f": ">f", "d": ">d"}
    while data:
        (size,) = struct.unpack_from(">I", data)
        assert 4 <= size <= len(data) - 4 and size % 4 == 0
        body, data = data[4 : 4 + size].tobytes(), data[4 + size :]

        def string(buf):
            end = buf.index(0)
            return buf[:end].decode(), buf[(end // 4 + 1) * 4 :]

        path, body = string(body)
        types, body = string(body)
        assert types.startswith(",")
        parts = []
        for tag in types[1:]:
            if tag == "s":
                value, body = string(body)
            else:
                (value,) = struct.unpack_from(formats[tag], body)
                body = body[struct.calcsize(formats[tag]) :]
            parts.append(value)
        assert not body
        yield path.removeprefix("/omniphony/"), (types, parts)


def validate(packet, scene):
    decoded = dict(decode(packet))
    kinds, (sample, generation, count, cartesian) = decoded["spatial/frame"]
    assert kinds == ",hhii" and cartesian == 0
    assert decoded["timestamp"] == (",hd", [sample, sample / scene.rate])
    ref = scene.frame(round(sample * 1e9 / scene.rate))
    assert count == len(ref["objects"])
    for i, obj in enumerate(ref["objects"]):
        form, payload = decoded[f"object/{i}/xyz"]
        assert form == ",fffiiiihs" and payload[3:] == [
            -1,
            0,
            0,
            0,
            generation,
            obj["label"],
        ]
        assert math.dist(payload[:3], obj["xyz"]) < 1e-6
    return sample, generation


def run(args, session):
    binary = args.app / "AudioControlAPI.exe"
    client = Audatown(session)
    client.seek(1.25)
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as osc,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as adm,
        SpatialScene(args.scene, preview_all=True) as scene,
    ):
        osc.bind(("127.0.0.1", 0))
        osc.settimeout(4)
        endpoint = f"127.0.0.1:{osc.getsockname()[1]}"
        adm.bind(("127.0.0.1", 0))
        adm.settimeout(4)
        common = [binary, "--session", session]
        command = [
            *common,
            "serve",
            "--port",
            "0",
            "--allow-transport",
            "--scene",
            args.scene,
            "--preview-all",
            "--follow-stdin",
            "--adm-to",
            f"127.0.0.1:{adm.getsockname()[1]}",
            "--omniphony-to",
            endpoint,
            "--seconds",
            "12",
        ]
        with subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc:
            try:
                reply = json.loads(proc.stdout.readline())
                assert reply.get("ok"), reply
                uri = reply["url"]

                def pair(role):
                    command = [
                        *common,
                        "viewer-key",
                        "--role",
                        role,
                        "--port",
                        str(urlsplit(uri).port),
                    ]
                    return json.loads(subprocess.check_output(command, timeout=6))[
                        "token"
                    ]

                def launch(cmd, token):
                    result = subprocess.run(
                        [*cmd, uri],
                        check=False,
                        input=token + "\n",
                        capture_output=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=10,
                    )
                    assert result.returncode == 0, result.stderr[:200]
                    return result.stdout.strip()

                js = [args.node, ROOT / "tests" / "scene_client.cjs"]
                with concurrent.futures.ThreadPoolExecutor(4) as pool:
                    read, write = pool.map(pair, ("viewer", "transport"))
                    samples = [
                        pool.submit(launch, js, secret) for secret in (read, write)
                    ]
                    net = pool.submit(launch, [args.csharp], read)
                    wanted = scene.frame(1250000000)["objects"]
                    assert net.result().startswith("viewer 00:00:01:06 cursor "), (
                        net.result()
                    )
                    print("C#", net.result(), flush=True)
                    for result in samples:
                        info = json.loads(result.result())
                        assert (
                            info["xyz"] == list(wanted[0]["xyz"])
                            and not info["dropped"]
                        )
                        print("JS", info, flush=True)
                first = validate(osc.recv(65535), scene)
                assert first[0] == round(1.25 * scene.rate)
                decoded = dict(decode(adm.recv(65535)))
                for obj in wanted:
                    address = "/adm/obj/" + obj["id"]
                    assert decoded[address + "/mute"] == (",i", [0])
                    kind, pos = decoded[address + "/xyz"]
                    assert kind == ",fff" and math.dist(pos, obj["xyz"]) < 1e-6
                print(
                    "ADM-OSC XYZ and mute agree with the scene, original IDs retained.",
                    flush=True,
                )
                client.play(2)
                live = []
                end = time.monotonic() + 4
                while time.monotonic() < end and len(live) < 150:
                    sample, gen = validate(osc.recv(65535), scene)
                    if sample >= scene.rate * 2:
                        live.append((sample, gen))
                assert len(live) == 150 and live[-1][0] - live[0][0] > scene.rate
                assert len({s for s, _ in live}) >= 100
                client.stop()
                client.seek(0.5)
                for _ in range(120):
                    sample, gen = validate(osc.recv(65535), scene)
                    if sample == scene.rate // 2:
                        assert gen > live[-1][1]
                        break
                else:
                    raise AssertionError("Backward seek not seen")
                print(
                    "Verified 150 OSC bundles at playback plus backward seek. Positions within 1e-6.",
                    flush=True,
                )
                _, errors = proc.communicate(input=b"\n", timeout=5)
                assert proc.returncode == 0, errors[:300]
            finally:
                if proc.poll() is None:
                    proc.terminate()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("app", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--plugins", type=Path, required=True)
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--node", default="node")
    p.add_argument("--csharp", type=Path, required=True)
    opts = p.parse_args()
    with SpatialScene(opts.scene, preview_all=True) as scene:
        if scene.linked:
            p.error("Use an unbound scene. This test opens a new project with no matching track keys.")
        if not scene.frame(1_250_000_000)["objects"]:
            p.error("The test requires visible objects at 1.25 seconds.")
    opts.folder.mkdir(parents=True)
    with editor(
        opts.app, opts.folder / "editor", opts.plugins, access="transport"
    ) as descriptor:
        run(opts, descriptor)
