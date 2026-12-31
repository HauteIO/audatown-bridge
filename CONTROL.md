# Track and timeline services · version 1

Use the [proposed editor integration](https://github.com/HauteIO/audatown/tree/feature/control-bridge) or another host advertising `control: 1`. Call `session.get`, then `control.capabilities` with the active `sessionId` and `projectId`. Inspect `methods` and the effective `allowed` list. The earlier core-only host at `6d761f3` returns `UNSUPPORTED`. The Python entry point is `Audatown().controls()`.

## Track identity

A `trackId` lasts for the active project session. A persistent key survives a save and reopen. A client stores its own external channel ID alongside the project identity and that key. The editor stores no external channel list. Never reconnect by track number or title. If a key disappears or occurs on two tracks, ask the operator to identify the correct track.

```python
from audatown import Audatown

api = Audatown().controls()
snapshot = api.snapshot()
for track in snapshot["tracks"]:
    print(track["id"], track["name"], track["key"])
```

The following example edits a track selected by the operator. Run it on a copy. Binding without a color preserves the current palette entry. Monitor changes do not affect a CAF render.

```python
track_id = input("Choose the exact track ID printed above  ")
key = api.bind(snapshot, track_id)["key"]
mapping = {"external-channel-A": key}
api.set_color(api.snapshot(), key, "#2E9AD1")
api.mix(api.snapshot(), key, "mute", True)
api.mix(api.snapshot(), key, "mute", False)
```

## Reversible batch edits

The sample positions are absolute frames at the track rate. One call accepts 1–256 strictly increasing frames inside unstretched clips on one uniquely bound track. Gaps, boundaries, nonpositive frame numbers and overlaps are rejected. Stop playback first. The plan expires after five minutes, a newer preview, a project change or a native history change.

```python
state = api.snapshot()
row = api.resolve(state, mapping["external-channel-A"])
rate = row["rate"]
plan = api.preview_split(state, row["key"], [2 * rate, 4 * rate])
print(plan)
if input("Apply this exact split plan? [y/N] ") == "y":
    applied = api.apply_split(plan)
    print(applied)
    if input("Undo that split now? [y/N] ") == "y":
        print(api.undo_split(applied))
```

The editor issues one native split operation, verifies the clip count, track bounds and history step and leaves saving to the operator. Targeted undo only accepts the last matching split while the project and revision still match. Normal editor undo remains available. No samples are transmitted to the model. A split creates clip boundaries and does not replace dialogue.

## Control methods

All names below have the prefix `control.`. Session and project IDs are required throughout. Use a fresh 32-character lowercase hex `requestKey` and the reviewed `expectedRevision` for every new command, including previews. The snapshot, capability query and job lookup use the scope only plus their specific fields. Cancellation identifies an existing job within the same project. Never replay a timed-out write automatically.

| Method | Input or behavior |
| --- | --- |
| `capabilities` | Returns version, supported methods and allowed methods. |
| `snapshot` | Use `detail=true` for editing, `false` for lightweight monitoring. Clip and track frame counts are decimal strings. |
| `viewport` | `start` and `span` in seconds. Requires transport access. Neither seeks nor moves audio. |
| `bind` | Current `trackId` and `key`, empty for an unbound track. An optional `color` uses `#RRGGBB`. Returns a persistent key. |
| `color`, `mix` | Require the current ID and a unique key. Send `color` or `control` set to `mute` or `solo` with a boolean `value`. |
| `previewSplit` | `trackId`, `key`, array of decimal `frames`. Returns a plan, rate, original duration and clip counts. |
| `applySplit`, `undoSplit` | `planId` with the revision from the preview or successful apply respectively. |
| `import`, `render` | Original absolute `caf` path, decimal `frames`, integer `rate` and ordered channel `layout`. The editor must be stopped. |
| `job`, `cancel` | `job` is the transfer request key. Check `status` and `error` before using output. |
| `save` | Absolute `path` for the open AUP4 or a new destination. Reject existing unrelated files. |

## CAF and clock

Import makes one new mono track per included physical channel. Each slot contains a unique `label` and `color`. For render add the verified track ID and key. The Python wrapper resolves IDs from keys. A null slot is legal only for verified digital silence. Every rendered track must start at zero and end at the original frame count at the original rate. The render includes track effects, excludes master processing and ignores monitoring mute and solo.

The Python calls `import_caf` and `render_caf` return a job. Poll `job(id)` until `done` or `failed`. The wrapper creates a fresh `.audiocontrol-<requestKey>` directory inside the chosen output directory. Only consume `render.caf` after completion. For long work, provide your own request key from `secrets.token_hex(16)` so you can query the job after a timeout.

Use the [Rust reader](rust/audatown-clock/) or Python `Clock` for playback. The visible range has its own read-only 64-byte mapping named `Local\AudioControl-View-<map>`. Snapshot the eight little-endian 64-bit words between two identical nonzero even sequence reads. Validate magic `0x4d33565400010001`, session and project IDs, then read the start and span as doubles. Flags 0 and 1 indicate pinned and follow. The final word is reserved.

## Sample editing and timeline events

For sample windows and edit plans, check the separate [audio service](AUDIO.md) with `audio.capabilities`. Timeline followers can read `timeline.events`. Both services are available on the proposed 0.4 host. An editing and files grant alone cannot access PCM. Keep bulk audio off MCP and the playback clock. New processors can use bounded uploads and the existing preview, apply and undo operations without a new editor build.
