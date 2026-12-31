# SPDX-License-Identifier: GPL-3.0-only
"""Console example. Default operation is read-only. Add --play 2.5 to play."""

from pathlib import Path
import argparse
import sys
import json

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "clients"))
import acwire as ac
import audioctl


def main():
    parser = argparse.ArgumentParser(description="Aplicación de ejemplo sin IA.")
    parser.add_argument("--session", type=Path, default=ac.DEFAULT)
    parser.add_argument("--play", help="Reproducir desde este segundo, por ejemplo 2.5")
    args = parser.parse_args()
    client = ac.load_session(args.session)
    session = ac.data(client, "session.get")
    if not session["projectId"]:
        raise SystemExit("Abre el proyecto en Audatown.")
    context = {k: session[k] for k in ("sessionId", "projectId")}
    # Preserve the initial project and revision. Do not refresh them silently
    # when a command was based on the contents of a specific timeline.
    page = ac.data(client, "tracks.list", dict(context, limit=20))
    print(json.dumps(page, ensure_ascii=False, indent=2))
    if args.play is None:
        return
    if "transport" not in session["grants"]:
        raise SystemExit("El perfil actual solo permite leer.")
    method = "transport.seek"
    request = ac.arguments(session, method, {"targetNs": audioctl.seconds(args.play), "mode": "play"})
    # In a long-lived application keep this key and payload until resolved.
    print("requestKey", request["requestKey"], flush=True)
    reply = audioctl.observe(client, ac.request(client, method, request))
    print(json.dumps(reply, ensure_ascii=False, indent=2))
    if not reply["ok"] or reply["data"]["status"] != "observed":
        raise SystemExit("Consulta operation.get o session.get antes de decidir si corresponde reintentar.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        raise SystemExit(str(error))
