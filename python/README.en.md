# Audatown for Python

**audatown-control 0.4.0** · Windows x64 · 64-bit Python 3.10+ · tested with CPython 3.11

Use `Audatown` for project queries and commands. Use `Clock` for a local read-only timeline. Both connect directly to an Audatown build with the AudioControl bridge. You can leave the MCP server and all viewers closed. The editor has no dependency on this package.

[Spanish guide](README.md) · [API reference in Spanish](REFERENCIA.md) · [Integration guide](../README.md#build) · [Bridge](../README.md)

## Install from source

Run these commands from the repository root. The base SDK has no third-party runtime dependencies. For optional [PCM and analysis](../AUDIO.md) or the [WebSocket viewer](../VIEWERS.md) use `python -m pip install ".\python[audio,viewer]"` from the repository root. For the optional native reader install the Windows x64 MSVC Rust toolchain and run `.\tools\Build-PythonNative.ps1` before installation.

```powershell
python -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install --no-deps .\python
& $py -I -m audatown --version
& $py -I -B -m unittest discover -s .\python\tests -v
```

Start the integrated editor and enable **Read only** or a higher level under **Preferences → General → AudioControl**. Restart the editor after changing that preference. Open a test file in the first window. Run your scripts as the same Windows user on the same machine and desktop session.

```powershell
& $py -I .\python\examples\inspect_project.py
& $py -I .\python\examples\follow_clock.py --seconds 10
& $py -I .\python\examples\follow_clock.py --scene --seconds 10
& $py -I .\python\examples\events.py --seconds 15
```

The English examples print results in the console. The optional Tkinter demo `probar_escena.py` and the original CLI help and error strings are in Spanish. To run the original examples from source, change into `python` and use `python -m ejemplos.proyecto` or `python probar_escena.py`. In the original Spanish guide, `Audatown-Python` refers to this `python` folder.

## Inspect the project

```python
from audatown import Audatown, from_ns

editor = Audatown()
info = editor.session()
print(info["grants"])
if info.get("projectId"):
    for track in editor.tracks():
        for clip in editor.clips(track["trackId"]):
            print(track["name"], clip["title"], from_ns(clip["startNs"]))
```

| Need | Python entry points |
| --- | --- |
| Current project, grants and bridge counters | `session()`, `bridge_info()` |
| Tracks, clips and installed effects | `tracks()`, `clips(track_id)`, `effects()` |
| Command discovery | `commands()`, `describe_command(command)`, `command_state(command)` |
| Playback | `transport()`, `seek(seconds)`, `play(seconds)`, `pause()`, `resume()`, `stop()` |
| Loops and selection | `loop()`, `set_loop(start, end)`, `clear_loop()`, `select(start, end)`, `select_track(track_id)` |
| Clip title with local approval | `rename_clip(track_id, clip_id, title)` |
| History and confirmation | `events(after)`, `watch(...)`, `operation(operation_id)`, `wait(operation_id)` |

Times supplied to the public control methods are in seconds. Use decimal strings for exact input. The Python client supplies the session, project, revision, request key and transport epoch as appropriate. A rename can wait for a local decision. Check the returned operation ID before repeating an uncertain change. Create a new client after restarting the editor or changing projects.

In a build with extended services, `Audatown().controls()` returns a project-scoped `TrackControls` client. See [track identity, batch edits and CAF](../CONTROL.md).

## Drive a renderer

```python
from audatown import Clock, Scene, ScenePlayer

scene = Scene.load("python/ejemplos/escena.json")
player = ScenePlayer(scene, repeat=True)
with Clock(backend="python") as clock:
    for frame in clock.frames(5, duration=10):
        pose = player.update(frame)
        if pose is not None:
            print(pose.frame.seconds, pose.points, pose.reset_trails)
```

In a render loop keep a single `Clock` open. Call `clock.sample()` once per frame for every object. Use `frame.time_ns` as absolute project time. Zero is valid. If time is `None`, hold the last pose briefly or hide it. Reset trails after a discontinuity. A moving sample is an output estimate. A stable paused or stopped sample is a cursor. The sample scene supplies synthetic XYZ positions. Real Atmos positions must come from the viewer's metadata.

`Clock(backend="python")` uses the standard library. `Clock(backend="rust")` requires the locally compiled `audatown/_scan.dll`. With `"auto"` the library attempts Rust and falls back to Python. This reader is loaded in the Python process. The editor loads a different library, `AudioControlBridge.dll`. Rust source and license notices are in [audatown/_scan.rs](audatown/_scan.rs) and [native](native/).

## Change transport deliberately

These commands start playback at 2.5 seconds and then stop it. Use a test project longer than three seconds with transport permission. Running the script without arguments only queries state.

```powershell
& $py -I .\python\examples\transport.py --play 2.5
& $py -I .\python\examples\transport.py --stop
```

## Reconnect or diagnose

- `offline` or `DISCONNECTED`. Check the editor build, manifest and startup setting. `Clock.frames()` retries automatically. In a renderer, call `reconnect()` outside the drawing loop.
- `no_project` or `NO_PROJECT`. Open a project in the authorized window.
- `FORBIDDEN`. Inspect `session()["grants"]`. Only use permissions you need.
- `STATE_MISMATCH`. Stop playback before moving the idle cursor or setting a loop. To jump during playback use `play(seconds)`.
- `RESULT_UNKNOWN` or `PENDING`. Check state and operation history before considering another change.

For a nondefault session, use `Audatown(path)` for its `.ac` descriptor and `Clock(clock_path)` for the separate `.ac.clock` descriptor. The examples take `--session` or `--clock` respectively. Never send these files to another person.

## Verify against a private editor

Follow [the build guide](../README.md#build) to stage a test editor and its Qt platform plug-in first. The live test uses its own silent WAV and temporary profile. It does not open a user project or start an MCP server. The optional flag also runs the native reader.

```powershell
& $py -I -B -X utf8 .\python\test_bridge.py C:\ac\app C:\ac\py-test --plugins C:\ac\plugins --with-rust
```

[LICENSE](LICENSE) covers this client under GPL-3.0-only.
