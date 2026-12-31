# SPDX-License-Identifier: GPL-3.0-only
"""Read the public command descriptors from an active session. Never dispatch them."""

import argparse
from pathlib import Path
import sys
import json
from collections import Counter

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "clients"))
import acwire as ac


def collect(path, local_identifiers=False):
    session = ac.load_session(path)
    initial = ac.data(session, "session.get")
    if not initial["projectId"]:
        raise RuntimeError("Hace falta un proyecto abierto.")
    common = dict(sessionId=initial["sessionId"], projectId=initial["projectId"])

    def checked():
        current = ac.data(session, "session.get")
        if (
            current["revision"] != initial["revision"]
            or current["transport"]["epoch"] != initial["transport"]["epoch"]
        ):
            raise RuntimeError("La revisión o el transporte cambiaron. Repite la consulta desde reposo.")

    if initial["transport"]["state"] != "stopped":
        raise RuntimeError("Detén la reproducción antes de generar la lista.")
    info = ac.data(session, "bridge.info", {"sessionId": initial["sessionId"]})
    cmds = {}
    params = dict(common, limit=100)
    while True:
        page = ac.data(session, "commands.list", params)
        for row in page["items"]:
            name = row["command"]
            if name in cmds:
                raise RuntimeError("Identificador de comando duplicado.")
            desc = ac.data(session, "commands.describe", dict(common, command=name))
            if desc["command"] != name or desc["module"] != row["module"]:
                raise RuntimeError("Cambió el catálogo de comandos.")
            # Store only public descriptors and the state observed at collection.
            cmds[name] = {k: desc[k] for k in ("module", "command", "input", "enabled", "checked")}
        checked()
        if not page["nextCursor"]:
            break
        params["cursor"] = page["nextCursor"]
    if len(cmds) != info["registeredCommands"]:
        raise RuntimeError("Cambió el número de comandos.")
    if not local_identifiers:
        # Installed effect identifiers may include a URL-encoded Windows path.
        aliases = {}
        for item in cmds.values():
            parts = item["command"].split("/", 4)
            if len(parts) == 5 and parts[2] == "effects" and parts[3] in ("apply", "configure", "open"):
                alias = aliases.setdefault(parts[4], f"FX-{len(aliases) + 1:03d}")
                item["command"] = "/".join(parts[:4]) + "/" + alias
                item["localIdHidden"] = True
    return dict(
        build=info["build"],
        abi=info["abi"],
        state="stopped",
        count=len(cmds),
        modules=dict(sorted(Counter(v["module"] for v in cmds.values()).items())),
        commands=sorted(cmds.values(), key=lambda c: (c["module"], c["command"])),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description="Exportar las firmas visibles en el editor sin ejecutar ningún comando."
    )
    p.add_argument("output", type=Path, help="Nuevo archivo JSON")
    p.add_argument("--session", type=Path, default=ac.DEFAULT)
    p.add_argument(
        "--local-identifiers",
        action="store_true",
        help="Incluir identificadores originales de efectos. Pueden contener rutas privadas.",
    )
    args = p.parse_args()
    if args.output.exists():
        p.error("Elige otro nombre para el archivo.")
    result = collect(args.session, args.local_identifiers)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(result["count"], result["modules"])
