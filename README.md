# Audatown Bridge · AudioControl 0.4.0

A local bridge for **Audatown 4 on Windows x64**. Use Python or the CLI for automation, MCP for AI clients and shared memory for the playback clock. The editor remains the source of project time. These tools run without a separate viewer.

[Viewer guide](VIEWERS.md) · [Audio and assisted editing](AUDIO.md) · [Python en español](python/README.md) · [Extended controls](CONTROL.md)

The matching [editor fork](https://github.com/HauteIO/audatown) contains the host. A stock Audatown executable cannot load this bridge by itself.

| Editor branch | What to use it for |
| --- | --- |
| [feature/control-bridge](https://github.com/HauteIO/audatown/tree/feature/control-bridge) | Proposed editor integration for AudioControl 0.4.0. Includes the playback clock, viewport, mixer, persistent links, CAF, split plans, timeline events and opt-in PCM editing. |
| [Core host at 6d761f3](https://github.com/HauteIO/audatown/tree/6d761f373a8a0585d58a616a1363cc33d6da00fe) | Earlier 22-method host. Read projects, control playback and selections, set loops, confirm clip renames and follow the clock. |
| [feature/advanced-control](https://github.com/HauteIO/audatown/tree/feature/advanced-control) | Optional track keys, colors, mute and solo, the visible time range, CAF, save and split plans. |
| [feature/audiocontrol-0.4](https://github.com/HauteIO/audatown/tree/feature/audiocontrol-0.4) | Extended build with bounded PCM, batch edits, clip events and the separate Editing and PCM grant. |
| [integration](https://github.com/HauteIO/audatown/tree/integration) | The 0.4 editor with additional shortcuts for adjusting the height of every track and a change to the Testflow startup scenario. |

## Build

Use an x64 Developer PowerShell for Visual Studio 2022 with Ninja, CMake 3.31+, Git, Qt MSVC x64 and 64-bit Python 3.11. The tested Qt installation was 6.11.2. Follow the [Audatown build prerequisites](https://github.com/pcrlnd/audatown/blob/main/BUILDING.md). Use short paths and fresh output directories. This example starts at the bridge repository root.

```powershell
$ac = 'C:\ac'
$qt = 'C:\Qt\6.11.2\msvc2022_64'
git -c core.autocrlf=false clone --branch feature/control-bridge --recurse-submodules https://github.com/HauteIO/audatown.git "$ac\editor-src"
.\tools\Test-HostContract.ps1 -Source "$ac\editor-src"
.\tools\Build-Editor.ps1 -Source "$ac\editor-src" -Qt $qt -Build "$ac\b" -Install "$ac\editor" -Cache "$ac\cache"
.\tools\Build-Bridge.ps1 -Build "$ac\bd" -Install "$ac\bridge" -Revision 4
python -m venv "$ac\dev"
$py = "$ac\dev\Scripts\python.exe"
& $py -m pip install -r requirements-dev.txt
# Optional Rust clock reader. Skip if rustc is unavailable.
if (Get-Command rustc -ErrorAction SilentlyContinue) { .\tools\Build-PythonNative.ps1 }
.\tools\Build-Clients.ps1 -Python $py -Build "$ac\bc" -Dist "$ac\dist"
.\tools\Stage-Portable.ps1 -Editor "$ac\editor" -Bridge "$ac\bridge" -Clients "$ac\dist\AudioControl" -Output "$ac\app"
```

`Build-Editor.ps1` enables `AU_BUILD_CONTROL_BRIDGE`, which defaults to `OFF` in the editor. The first build may download dependencies. The proposed branch and `integration` already own the UTF-8 project filename buffer. For earlier branches or a Muse log directory with non-ASCII characters, `-ApplyPathFixes` applies any missing patches in `compat` to the checkout and its Muse submodule. The bridge works without changing the submodule. Staging creates a local test copy. For redistribution include the sources and notices required by each component.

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

## Multiple clients

Run `AudioControlAPI.exe capabilities` to discover services and their versions. Check `audio.capabilities` and `control.capabilities` for extension permissions. Run `AudioControlAPI.exe sessions` to list live default and named sessions. The `grants` array covers core commands. Check `edit` for track editing and `audio` for PCM access to the open project. Recheck the relevant capabilities before every write. Select one with `--instance NAME` before the subcommand. The default editor remains available to existing clients.

```powershell
.\AudioControlAPI.exe --instance studio launch --access read
# Open audio in the new editor before running the next commands.
.\AudioControlAPI.exe --instance studio diagnose --seconds 5
.\AudioControlAPI.exe --instance studio serve --hz 120 --fps 23.976
```

The [viewer guide](VIEWERS.md) covers the WebSocket protocol, optional transport role, timing, ADM-OSC, and passive [Omniphony Studio](https://github.com/mgth/Omniphony/releases/tag/v0.8.0) output. Use the same scene for different displays. The native clock does not need a relay.

## MCP

`AudioControlAPI.exe config` prints JSON and TOML examples. Use `AudioControlAPI.exe mcp` for stdio. With the editor open, start a new MCP process to discover the current feature set.

| Available capabilities at MCP startup | Tools |
| --- | ---: |
| Core host, or no active project | 16 |
| Track control services | 18 |
| Track services and an editing grant with `mcp --allow-splits` | 21 |

With the extended 0.4 editor and the separate `audio` grant, add `--allow-audio` to expose eight [assisted editing tools](AUDIO.md). That gives 26 tools, or 29 with `--allow-splits` too. Print the matching configuration with `config --allow-audio --allow-splits`. The client must ask the user before sending `confirmed: true` for apply or undo. The preview is a summary. Speech detection and correlation only provide candidates.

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

For the proposed `feature/control-bridge` branch or another 0.4 host, also run the following tests. Leave the machine idle during timing tests. The desktop checks cover all startup grants, mixed-version preferences and attempts to enable file or PCM access by default.

```powershell
& $py -I -B -X utf8 tests\discovery.py "$ac\app" "$ac\test-discovery" --plugins "$qt\plugins\platforms" --require-04
if ($LASTEXITCODE) { throw 'discovery' }
foreach ($test in @('run_extension', 'pcm_session', 'mcp_audio', 'linked_edit', 'relay')) {
    & $py -I -B -X utf8 "tests\$test.py" "$ac\app" "$ac\test-$test" --plugins "$qt\plugins\platforms"
    if ($LASTEXITCODE) { throw $test }
}
& $py -I -B tests\scene_benchmark.py
```

`tests/linked_edit.py` pairs synthetic tracks with objects 10 and 11. It replaces a one-second interval on ID 11 through MCP while a WebSocket viewer watches the same project. It checks the source, adjacent samples, persistent links, object visibility, transport time and undo. Before undo, it compares the rendered 24-bit CAF byte for byte with the expected channels while Solo is active. Add `--studio PATH_TO_EXE` to observe the same changes in Omniphony Studio.

For a separate editor built with the default CMake options, stage another test copy with the same DLL and CLI. Pass that copy to `tests/desktop_startup.py` with `--expect-disabled` to check that a valid manifest cannot start a session.

To exercise an installed, unmodified Studio, run `tests\omniphony_studio.py` with the same arguments plus `--studio PATH_TO_EXE --scene SCENE_FILE --all-linked`. Use an unlinked test scene of 3 to 32 objects present throughout and a duration of at least 25 seconds. The test only uses isolated profiles and synthetic audio. `tests\scene_clients.py` verifies JavaScript, the C# example and outgoing OSC in the same session. Use the same unbound scene and pass `--scene SCENE_FILE --csharp PATH_TO_COMPILED_EXAMPLE`. A scene linked to another project hides unmatched objects by design. The C# sources build with .NET Framework 4.8 and `System.Web.Extensions.dll`. Use Node.js 22+ for the JavaScript test.

Each run needs a fresh test directory. For ABI testing, `tests/host` contains two reference clock headers. The editor fork owns the actual implementation.

## Runtime boundaries

The C ABI is version 0.1. The host checks a pinned DLL digest and keeps Qt objects inside the editor. The DLL publishes local IPC and a playback estimate. The Python and MCP processes never run on the audio thread. Replacing a compatible DLL requires an updated digest in `bin\AudioControl.json` with Audatown closed. New internal editor services can still require a new editor build.

A staged profile starts with access off. Editing grants apply to local clients sharing that session. Extended editing can write files and has its own startup preference. Protect the session descriptors, use trusted binaries and keep credentials out of projects and Git. The playback estimate does not calibrate physical audio/display latency.

[GPL-3.0-only](LICENSE.txt). Third-party notices are included under the corresponding components. Developed with assistance from OpenAI Codex.
