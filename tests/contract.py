# SPDX-License-Identifier: GPL-3.0-only
"""JSON Schema, negative cases and concurrent clients. Only for editor_fixture.py."""

from pathlib import Path
import concurrent.futures, json, struct, subprocess, sys, time
from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "clients"))
import acwire as ac
import audioctl


def mcp_contract(binary, session, schemas, with_mix):
    count = 0
    for v in ("2025-11-25", "2026-07-28"):
        doc = json.loads((schemas / (v + ".json")).read_text(encoding="utf-8"))
        defs = "$defs" if "$defs" in doc else "definitions"

        def validate(kind, body):
            nonlocal count
            Draft202012Validator({"$ref": "#/" + defs + "/" + kind, defs: doc[defs]}).validate(body)
            count += 1

        prefix = [str(binary)] if binary.suffix == ".exe" else [sys.executable, "-B", str(binary)]
        with subprocess.Popen(
            prefix + ["--session", str(session), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as p:

            def send(payload):
                p.stdin.write(payload + b"\n")
                p.stdin.flush()

            info = {"name": "contract-check", "version": "0.1.0"}
            modern = v == "2026-07-28"

            def rpc(ident, method, params, kind):
                if modern:
                    prefix = "io.modelcontextprotocol/"
                    params["_meta"] = {
                        prefix + "protocolVersion": v,
                        prefix + "clientInfo": info,
                        prefix + "clientCapabilities": {},
                    }
                msg = dict(jsonrpc="2.0", id=ident, method=method, params=params)
                validate(kind + "Request", msg)
                send(ac.pack(msg))
                response = json.loads(p.stdout.readline())
                assert response["id"] == ident and "result" in response, response
                validate(kind + "Result", response["result"])
                validate("JSONRPCResponse", response)
                return response["result"]

            if modern:
                assert v in rpc(1, "server/discover", {}, "Discover")["supportedVersions"]
            else:
                assert (
                    rpc(
                        1,
                        "initialize",
                        dict(protocolVersion=v, clientInfo=info, capabilities={}),
                        "Initialize",
                    )["protocolVersion"]
                    == v
                )
                send(ac.pack(dict(jsonrpc="2.0", method="notifications/initialized")))
            tools = rpc(2, "tools/list", {}, "ListTools")["tools"]
            assert len(tools) == (18 if with_mix else 16)
            schemas_by_name = {tool["name"]: tool for tool in tools}
            assert ("audatown_mix_get" in schemas_by_name) == with_mix
            assert ("audatown_mix_set" in schemas_by_name) == with_mix

            def call(ident, name, args, expected):
                name = "audatown_" + name
                result = rpc(ident, "tools/call", dict(name=name, arguments=args), "CallTool")
                assert result["isError"] != expected
                body = result["structuredContent"]
                assert json.loads(result["content"][0]["text"]) == body
                Draft202012Validator(schemas_by_name[name]["outputSchema"]).validate(body)
                return body["data"] if expected else body["error"]

            s = call(3, "session_get", {}, True)
            ctx = dict(sessionId=s["sessionId"], projectId=s["projectId"])
            call(4, "tracks_list", ctx.copy(), True)
            call(5, "effects_list", dict(limit=2, **ctx), True)
            call(6, "transport_get", ctx.copy(), True)
            call(7, "loop_get", ctx.copy(), True)
            assert call(8, "transport_seek", dict(grant="edit"), False)["code"] == "BAD_REQUEST"
            send(b'{"jsonrpc":"2.0", "id":9, "method":"tools/list","method":"tools/call"}')
            assert json.loads(p.stdout.readline())["error"]["code"] == -32700
            p.stdin.close()
            assert p.wait(timeout=10) == 0
            assert not p.stderr.read()
    return count


def exercise(folder):
    s = ac.load_session(folder / "session.ac")

    def request(method, **params):
        return ac.request(s, method, params)

    def denied(r, code):
        assert not r["ok"] and r["error"]["code"] == code, (r, code)

    sid = ac.data(s, "session.get")
    assert sid["durationNs"] == "45000000000" and sid["transport"]["state"] == "stopped"
    ctx = dict(sessionId=sid["sessionId"], projectId=sid["projectId"])
    caps = ac.invoke(s, "bridge.capabilities")["data"]
    assert caps["abi"] == "0.1" and caps["version"] == 1
    assert caps["editorVersion"] and caps["services"]["core"] == caps["services"]["clock"] == 1
    assert caps["sessionId"] == sid["sessionId"] and caps["projectId"] == sid["projectId"]
    assert caps["limits"] == dict(jsonBytes=1048576, pageItems=100, events=256, clockSlots=256)
    assert len(set(caps["methods"])) == 22 and set(caps["allowed"]) <= set(caps["methods"])
    assert ("clip.rename" in caps["allowed"]) == ("rename" in sid["grants"])
    assert ("transport.seek" in caps["allowed"]) == ("transport" in sid["grants"])
    assert {"bridge.capabilities", "session.get", "tracks.list"} <= set(caps["allowed"])
    denied(request("bridge.capabilities", **ctx), "BAD_REQUEST")
    denied(request("bridge.capabilities", sessionId="0"), "STALE_SESSION")
    row = ac.data(s, "tracks.list", ctx)["items"][0]
    assert row["name"].startswith("Prueba reloj")
    denied(ac.request(dict(s, token="0" * 64), "session.get"), "FORBIDDEN")
    try:
        ac.request(dict(s, pid=s["pid"] + 1), "session.get")
        raise AssertionError("Server PID mismatch was accepted")
    except ConnectionError:
        pass
    denied(ac.exchange(s, b"not-json"), "BAD_REQUEST")
    denied(request("session.get", canEdit=True), "BAD_REQUEST")
    denied(request("transport.get", sessionId="111", projectId=ctx["projectId"]), "STALE_SESSION")
    denied(request("transport.get", sessionId=ctx["sessionId"], projectId="111"), "STALE_PROJECT")
    denied(request("commands.execute", command="command://app/quit", **ctx), "UNSUPPORTED")
    denied(request("effects.list", limit=0, **ctx), "BAD_REQUEST")
    denied(request("effects.list", cursor="100_x", **ctx), "STALE_CURSOR")
    denied(request("clips.list", trackId="t_99999", **ctx), "NOT_FOUND")
    denied(request("operation.get", operationId="9999999", **ctx), "NOT_FOUND")
    denied(request("transport.stop", **ctx), "BAD_REQUEST")
    for n in (0, ac.MAX + 1):
        h = ac._connect(s, 1.0)
        e = ac.event(None, True, False, None)
        try:
            ac._io(h, e, 4, struct.pack("<I", n))
            try:
                ac._io(h, e, 4, timeout=0.5)
                raise AssertionError("An illegal frame was accepted")
            except OSError:
                pass
        finally:
            ac.close(e)
            ac.close(h)
    cursor = ac.data(s, "effects.list", dict(limit=1, **ctx))["nextCursor"]
    guards = ac.arguments(sid, "transport.seek", dict(targetNs="2000000000", mode="cursor"))
    if "transport" in sid["grants"]:
        denied(request("transport.seek", **dict(guards, expectedRevision="0")), "STALE_REVISION")
        denied(request("transport.seek", **dict(guards, expectedEpoch="0")), "STALE_EPOCH")
        denied(request("transport.seek", **dict(guards, targetNs="2.3")), "BAD_REQUEST")
        denied(request("transport.seek", **dict(guards, targetNs="45000000001")), "BAD_REQUEST")
        denied(request("transport.seek", **dict(guards, mode="bad")), "BAD_REQUEST")
        denied(request("transport.seek", **dict(guards, grant="edit")), "BAD_REQUEST")
        first = audioctl.observe(s, request("transport.seek", **guards))["data"]
        assert first["status"] == "observed", first
        assert first == request("transport.seek", **guards)["data"]
        denied(request("transport.seek", **dict(guards, targetNs="3000000000")), "KEY_REUSED")
        result = audioctl.observe(
            s, ac.invoke(s, "selection.set", dict(startNs="1000000", endNs="2000000"))
        )
        assert result["ok"] and result["data"]["status"] == "observed"
        denied(request("effects.list", cursor=cursor, **ctx), "STALE_CURSOR")
    else:
        denied(request("transport.seek", **guards), "FORBIDDEN")
        denied(ac.invoke(s, "selection.set", dict(startNs="0", endNs="1000")), "FORBIDDEN")
        denied(ac.invoke(s, "loop.clear"), "FORBIDDEN")
    if "rename" not in sid["grants"]:
        denied(
            ac.invoke(s, "clip.rename", dict(trackId=row["trackId"], clipId="c_0", title="change")),
            "FORBIDDEN",
        )
    # Keep one connection half-open. The clock must continue to advance.
    with ac.ClockReader(s) as reader:
        h = ac._connect(s, 1.0)
        try:
            early = reader.sample()
            time.sleep(0.16)
            later = reader.sample()
            assert int(later["sequence"]) > int(early["sequence"]), (early, later)
        finally:
            ac.close(h)

    def get(i):
        if i % 2:
            return ac.data(s, "tracks.list", ctx)["items"][0]["name"] == row["name"]
        return ac.data(s, "session.get")["sessionId"] == ctx["sessionId"]

    with concurrent.futures.ThreadPoolExecutor(5) as executor:
        assert all(executor.map(get, range(100)))
    return dict(concurrent=100, grants=sid["grants"], requests="ok", negative="ok",
                services=caps["services"])


if __name__ == "__main__":
    folder = Path(sys.argv[1]).absolute()
    result = exercise(folder)
    if len(sys.argv) > 3:
        result["protocolSchemaValidations"] = mcp_contract(
            Path(sys.argv[2]).absolute(), folder / "session.ac", Path(sys.argv[3]),
            "control" in result["services"],
        )
    print(json.dumps(result))
