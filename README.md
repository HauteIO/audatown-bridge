# Audatown Bridge

A local bridge for **Audatown 4 on Windows x64**. Use Python or the CLI for automation, MCP for AI clients and shared memory for the playback clock. The editor remains the source of project time. These tools run without a separate viewer.

The matching [editor fork](https://github.com/HauteIO/audatown) contains the host. A stock Audatown executable cannot load this bridge by itself.

| Editor branch | What to use it for |
| --- | --- |
| [feature/control-bridge](https://github.com/HauteIO/audatown/tree/feature/control-bridge) | Minimal host for the proposed upstream change. Read projects, control playback and selections, set loops, confirm clip renames, follow the clock. |
| [feature/advanced-control](https://github.com/HauteIO/audatown/tree/feature/advanced-control) | Optional track keys, colors, mute and solo, the visible time range, CAF, save and split plans. |
| [integration](https://github.com/HauteIO/audatown/tree/integration) | Extended services, track height controls and support for reopening the test project. |

## Build

Use an x64 Developer PowerShell for Visual Studio 2022 with Ninja, CMake 3.31+, Git, Qt MSVC x64 and 64-bit Python 3.11. The tested Qt installation was 6.11.2. Follow the [Audatown build prerequisites](https://github.com/pcrlnd/audatown/blob/main/BUILDING.md). Use short paths and fresh output directories. This example starts at the bridge repository root.

```powershell
$ac = 'C:\ac'
$qt = 'C:\Qt\6.11.2\msvc2022_64'
git -c core.autocrlf=false clone --branch feature/control-bridge --recurse-submodules https://github.com/HauteIO/audatown.git "$ac\editor-src"
.\tools\Test-HostContract.ps1 -Source "$ac\editor-src"
.\tools\Build-Editor.ps1 -Source "$ac\editor-src" -Qt $qt -Build "$ac\b" -Install "$ac\editor" -Cache "$ac\cache"
.\tools\Build-Bridge.ps1 -Build "$ac\bd" -Install "$ac\bridge" -Revision 3
python -m venv "$ac\dev"
$py = "$ac\dev\Scripts\python.exe"
& $py -m pip install -r requirements-dev.txt
.\tools\Build-Clients.ps1 -Python $py -Build "$ac\bc" -Dist "$ac\dist"
.\tools\Stage-Portable.ps1 -Editor "$ac\editor" -Bridge "$ac\bridge" -Clients "$ac\dist\AudioControl" -Output "$ac\app"
```

`Build-Editor.ps1` enables `AU_BUILD_CONTROL_BRIDGE`, which defaults to `OFF` in the editor. The first build may download dependencies. The `integration` branch includes a separate fix for Unicode project paths. For earlier branches or a Muse log directory with non-ASCII characters, pass `-ApplyPathFixes` to apply the missing patches in `compat` to the editor checkout and its Muse submodule. Staging creates a local test copy. For redistribution include the sources and notices required by each component.

## Connect

1. Open `C:\ac\app\bin\Audatown4.exe`. Go to **Preferences → General → AudioControl**. Choose **Read only**, restart and open a test file in the first window. Choose **Transport** if you also want playback controls.
2. Run `C:\ac\app\AudioControlAPI.exe session`. Check the project, revision and grants before a change. Each session is tied to its initial project. Reconnect after closing it.
3. For Python, run `python -m pip install --no-deps .\python`. The optional Rust accelerator can be compiled with `.\tools\Build-PythonNative.ps1` before installation. The standard library reader works without it.

```python
from audatown import Audatown

editor = Audatown()
print(editor.session())
print(editor.tracks())
```

[Python in English](python/README.en.md) · [Python en español](python/README.md) · [Rust clock](rust/audatown-clock/) · [Extended controls](CONTROL.md)

## MCP

`AudioControlAPI.exe config` prints JSON and TOML examples. Use `AudioControlAPI.exe mcp` for stdio. With the editor open, start a new MCP process to discover the current feature set.

| Available capabilities at MCP startup | Tools |
| --- | ---: |
| Core host, or no active project | 16 |
| Track control services | 18 |
| Track services and an editing grant with `mcp --allow-splits` | 21 |

Start with `audatown_session_get`. The default server cannot apply split plans. The opt-in server can edit bound tracks. Review the frames before approving a split. The client must enforce this review. A clip rename also requires local confirmation. Project saving and CAF file transfer are direct local API calls only.

## Verify

The native build runs the ABI lifecycle and clock tests. The editor checks use disposable profiles and synthetic media. The only required Qt platform plug-in for them is `qoffscreen.dll`. Adjust the Qt path to match your installation.

```powershell
& $py -m pip install --no-deps .\python
& $py -I -B -m unittest discover -s .\python\tests
& $py -I -B -X utf8 tests\run_suite.py "$ac\app" "$ac\core-check" --plugins "$qt\plugins\platforms"
& $py -I -B -X utf8 tests\desktop_startup.py "$ac\app" "$ac\desktop-check" --plugins "$qt\plugins\platforms"
cargo test --locked --all-targets --manifest-path rust\audatown-clock\Cargo.toml
```

For the `integration` editor use `tests\run_extension.py` in place of the two core editor checks. Each run needs a fresh test directory. For ABI testing, `tests/host` contains two reference clock headers. The editor fork owns the actual implementation.

## Runtime boundaries

The C ABI is version 0.1. The host checks a pinned DLL digest and keeps Qt objects inside the editor. The DLL publishes local IPC and a playback estimate. The Python and MCP processes never run on the audio thread. Replacing a compatible DLL requires an updated digest in `bin\AudioControl.json` with Audatown closed. New internal editor services can still require a new editor build.

A staged profile starts with access off. Editing grants apply to local clients sharing that session. Extended editing can write files and has its own startup preference. Protect the session descriptors, use trusted binaries and keep credentials out of projects and Git. The playback estimate does not calibrate physical audio/display latency.

[GPL-3.0-only](LICENSE.txt). Third-party notices are included under the corresponding components. Developed with assistance from OpenAI Codex.
