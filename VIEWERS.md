# Connecting viewers

AudioControl 0.4 has one source of project time, the Audatown playback clock. A viewer can read that clock directly or subscribe to a relay. The relay can evaluate one scene and send the same object poses to multiple clients. All viewer outputs are optional. The editor keeps the audio.

| Receiver | Interface | Returned data or commands |
| --- | --- | --- |
| Native viewer on this Windows machine | [Rust](rust/audatown-clock/), [C++](include/ac_clock_reader.hpp), [Python](python/examples/follow_clock.py) | Read-only clock without the relay |
| [Python](python/examples/follow_viewer.py), [JavaScript](viewers/javascript/audiocontrol.js), [C#](viewers/csharp/AudioControlViewer.cs) or another WebSocket client | JSON-RPC 2.0 over WebSocket | Clock, optional poses, snapshots and events. Separate optional transport role |
| A generic time listener | `--osc-to` | One outbound AudioControl clock packet per tick |
| An [ADM-OSC](https://immersive-audio-live.github.io/ADM-OSC/) display | `--adm-to` | Outbound Cartesian position and mute subset |
| [Omniphony Studio 0.8.0 for Windows x64](https://github.com/mgth/Omniphony/releases/tag/v0.8.0) | `--omniphony-to` | Passive OSC, no changes to Studio. No renderer controls |

## Start on the same machine

Open Audatown with bridge support, grant read access and open a project. Use `sessions` to find the running editor. The following PowerShell commands assume the portable editor directory. For a named session, place `--instance studio` before every subcommand. A private `--session` file is an alternative. An instance name represents a session created by AudioControl.

```powershell
$api = '.\AudioControlAPI.exe'
& $api sessions
& $api serve --port 8765 --hz 120 --fps 29.97df --start-tc '01:00:00;00'
```

Run `.\AudioControlAPI.exe viewer-key --port 8765` in a second terminal. Paste only the temporary `token` into a trusted viewer, for example [monitor.html](viewers/javascript/monitor.html) opened from a local checkout. The sample monitor accepts read-only keys on IPv4 loopback. Keep the token out of URLs, shell history, chat, logs and projects. It expires with this relay. Starting a new relay rotates the keys.

Use `--port 0` for an available port. Use `--expect-session ID --expect-project ID` when a launcher has already selected a session. A changed project requires a new pairing. A launcher may pipe stdin to `serve --follow-stdin` and close the pipe to stop the relay and release its scene.

### Spatial example

```powershell
& $api serve --scene .\room.json --preview-all --hz 120 --adm-to 127.0.0.1:9001
```

Save the following as `room.json`. The object moves from left to right over ten seconds. Add `--repeat-scene` to repeat just the metadata.

```json
{"title":"Room","rate":48000,"durationSeconds":10,"objects":[
  {"id":"10","label":"ID: 10","color":"#5CD9AD","keys":[[0,-0.8,0.2,0],[5,0,0.6,0.7],[10,0.8,0.2,0]]}
]}
```

For track-linked sessions, use the extended editor. Pair each ID with the persistent key produced by `Audatown().controls().bind(...)`, or use a scene that already contains these associations. `mix` lists existing keys. Pass `--bind 10=KEY` once per association. `--require-match` refuses startup if no association resolves. A key belongs to a particular project. Never infer it from the track's title or list position.

By default, unlinked, missing, ambiguous or muted tracks produce no object. When any track is soloed, only linked solo tracks can appear. `--preview-all` explicitly adds unassigned objects without changing the project. It does not repair broken associations or bypass an active solo. Mixer state is sampled separately at up to 30 Hz. A fixed bed such as LFE should be excluded from a moving-object scene. No object positions are inferred from mono audio. Reopen the scene after revising the source metadata or associations.

### Omniphony Studio

Start an official Studio process and the relay in separate terminals. Reserve the port for Studio and keep the ordinary OSC clock and ADM-OSC on different ports.

```powershell
& '.\omniphony-studio-egui.exe' --listen-only --listen-port 19180 --stats-interval 0.5
```

```powershell
& $api serve --scene .\room.json --preview-all --hz 120 --omniphony-to 127.0.0.1:19180
```

[Passive mode](https://github.com/mgth/Omniphony/blob/v0.8.0/omniphony-studio-egui/src/main.rs#L37-L49) receives the Studio protocol without starting or registering a renderer. This adapter does not provide playback controls from Studio, Atmos decoding, speaker rendering, bed routing, video, room calibration or two-way editing. Studio chooses its appearance. The Windows build tested here reports incoming packets and the number of sources through its [statistics output](https://github.com/mgth/Omniphony/blob/v0.8.0/omniphony-studio-egui/src/app.rs#L1009-L1028). Statistics are updated on redraw. A blank stationary scene can go idle. Keep the receiver on a trusted network. AudioControl sends the Studio stream to loopback only. Studio may bind to all interfaces. No firewall change is required by this project.

Studio uses [dense slot numbers](https://github.com/mgth/Omniphony/blob/v0.8.0/omniphony-studio-egui/core/src/osc/dispatch.rs#L777-L822). The adapter retains the scene label, reindexes visible slots from zero, and changes the generation on seeks and visibility changes. It sends immediate OSC bundles with `/omniphony/spatial/frame`, `/omniphony/timestamp`, metadata, [XYZ packets](https://github.com/mgth/Omniphony/blob/v0.8.0/omniphony-studio-egui/core/src/osc/parser.rs#L670-L743) and available meters. The XYZ direct speaker index is -1. A slot number can change when a different track is muted. Do not store it as an object identity.

### Other OSC receivers

Use only dedicated visualizer ports. OSC is connectionless and carries no authentication. A renderer listening to ADM-OSC may act on mute messages. No packets are sent without an explicit destination. Both spatial adapters send full updates on playback, changes and seeks. An unchanged stationary pose is refreshed at about 4 Hz when the clock is faster. An offline clock or clean shutdown clears the scene. Receivers should also time out stale data after a crash or packet loss.

* `--adm-to 127.0.0.1:PORT` can be specified up to four times. Positions use `/adm/obj/n/xyz ,fff`. `/adm/obj/n/mute ,i` uses 1 for hidden and 0 for visible. These are the [position and mute messages in ADM-OSC](https://immersive-audio-live.github.io/ADM-OSC/). Positive numeric IDs stay fixed. For nonnumeric or zero-based IDs use `--adm-first 1` to number all objects by scene order. Keep the same order across exports. No gain, listener or recording controls are sent.
* `--osc-to 127.0.0.1:PORT` sends `/audiocontrol/clock ,fssssss`. The first value is approximate seconds. The following strings carry `positionNs`, `timecode`, `state`, `quality`, `epoch` and `frame` in that order. A missing position has an empty decimal string. This is a separate AudioControl message following the [OSC encoding](https://opensoundcontrol.stanford.edu/spec-1_0.html).

## WebSocket contract v1

The endpoint is `ws://127.0.0.1:8765/` by default. Every request has a unique ID, a method and an object of parameters. Send `viewer.hello` within four seconds, using `{"token":"…"}`. Never send an editor token. The result names the session, project, role, timecode configuration and optional scene. Pair again on disconnect. The relay sends no samples or project paths.

| Method | Parameters and behavior |
| --- | --- |
| `viewer.subscribe` | `{"clock":true,"events":true}`. Every event subscriber receives an initial reset. Take a new snapshot on reset or any gap. |
| `viewer.state`, `viewer.snapshot` | Empty object. Current scope, revision and transport, plus sanitized track data in the snapshot. |
| `viewer.ping`, `viewer.diagnostics` | Empty object. Monotonic time or sampling, skipped frames, coalescing and UDP send errors. |
| `transport.seek` | Optional transport role. Current `sessionId`, `projectId`, `expectedRevision`, `expectedEpoch`, new 32-digit lowercase hex `requestKey`, `mode` of `play` or `cursor` and decimal `targetNs`. |
| `transport.pause`, `transport.resume`, `transport.stop` | Same current guards, omit mode and target. Verify state after a lost response. |

Start `serve --allow-transport` only when explicitly granting that role. The editor must also grant transport. Fetch the separate role key with `viewer-key --role transport`. No role grants PCM, arbitrary command dispatch, project saving or editing. Browser origins are explicit. Additional trusted origins can be supplied with `--origin`. LAN service requires an explicit private IPv4 address, `--allow-lan`, `--cert` and `--tls-key`. Use a valid trusted certificate and WSS. There is no built-in network clock discipline. Use loopback or the direct clock for the lowest jitter. See the [WebSocket server options](https://websockets.readthedocs.io/en/15.0.1/reference/asyncio/server.html).

The `clock` notification carries decimal strings for nanoseconds, frame numbers, sequence, epoch and stream IDs. A null position represents a gap. Hold the last usable pose briefly and never extrapolate across an epoch change. Reset trails at a discontinuity. A scene adds `scene.rate`, `scene.sample` and `scene.objects` with `id`, `label`, `color`, `xyz` and optional meter values. Render the newest usable tick. A slow connection can skip ticks. The `events` notification carries core and optional coalesced timeline changes. A dropped or overflowing event subscription requires a snapshot.

## Timing

Use `diagnose --seconds 5 --hz 120` to measure the local reader. `calibrate 18 20 17 19` estimates the display lead from independent visual-minus-audio measurements in milliseconds. Use `--lead-ms` to compensate display delay, `--offset-ms` for the picture origin and `--scene-offset-ms` for metadata time minus editor time. All timing starts at Audatown's output estimate or stopped cursor. Reader cost, packet rate, GPU refresh rate and physical lip sync are different quantities.

Use `FrameRate.parse("29.97df")` in Python, `FrameRate::new(30000, 1001, true)` in Rust or `FrameRate::make(30000, 1001, true)` in C++. Integer frame math supports fractional rates, start timecode and the 29.97/59.94 drop-frame numbering rules. Compare the [FFmpeg timecode implementation](https://ffmpeg.org/doxygen/trunk/timecode_8c_source.html).

## Compact metadata interchange

`.acscene` is an AudioControl cache, version 1. Its binary prefix is the eight ASCII bytes `ACSCENE1` followed by a little-endian uint32 JSON byte count, then UTF-8 JSON (at most 1 MiB). Required fields are `version:1`, integer `rate`, `duration` in samples, `coordinates:"ADM"`, `interpolation` (hold, linear, guarded) and an ordered array `objects`. Each object has a unique string `id`, `label`, `color` (#RRGGBB), positive integer `count`, optional track `key` and optional sorted, disjoint `active` sample intervals [start, end). X is right, Y is front and Z is up in a normalized cube.

After the header, store each object's records consecutively. A record is 20 bytes, little-endian `<Qfff`, with an increasing absolute sample index and three float32 coordinates in [-1, 1]. Guarded interpolation holds jumps over 0.2 units or gaps over half a second. Treat files as immutable during playback. A mapped cache is validated once. A seek uses binary search per object. A small JSON scene instead uses the pre-existing sample format above with seconds and Z from 0 to 1.
