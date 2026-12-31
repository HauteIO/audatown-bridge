# PCM and assisted editing in AudioControl 0.4.0

This extension is included in the [proposed editor integration](https://github.com/HauteIO/audatown/tree/feature/control-bridge) and [full editor](https://github.com/HauteIO/audatown/tree/integration). It requires a stopped project and a separate **Editing and PCM** grant. The existing `edit` level still refuses PCM. The `audio` level also includes editing and local file operations for trusted clients using that session. The default installation grants neither.

## Python

From the repository root, install `python -m pip install ".\python[audio]"`. Run `AudioControlAPI.exe --instance dialogue launch --access audio` from the staged installation. Open a copy of the project in that editor. Choose a different name for each editor. The following example only reads and analyzes.

```python
from audatown import Audatown

client = Audatown.for_instance("dialogue")
audio = client.audio()
state = audio.snapshot()
for row in state["tracks"]:
    print(row["id"], row["key"], row["name"], row["rate"], row["start"], row["end"])
track = state["tracks"][0]
start = max(0, int(track["start"]))
end = min(int(track["end"]), start + track["rate"] * 5)
if end > start:
    block = audio.read_samples(track["id"], start, end, state=state)
    print(block.analyze())
    print(block.silence_regions(), block.detect_dialogue())
```

All ranges are absolute project sample indices at the **track's own rate**, with an exclusive end. The track ID is scoped to the current session. Only a unique persistent key should be kept across sessions. `iter_samples` reads larger ranges in bounded chunks using one pinned revision. These samples are dry, ahead of the live fader and effects. Each channel is one float32 plane.

Use [dialogue.py](python/examples/dialogue.py) to preview an explicitly selected pair. At 48 kHz, `python .\python\examples\dialogue.py t_1 t_2 48000 144000 240000 --instance dialogue --crossfade 240` prepares a replacement from the donor's fifth second into seconds 1–3 of the destination. Replace the example track IDs with those in your snapshot. Only `--interactive` offers to apply or undo. The script does not save.

```python
with audio.transaction(state) as tx:
    tx.gain(track["id"], start, end, -3.0)
    tx.mix(track["id"], pan=0.1)
    plan = tx.preview()

print(plan["edits"])
if input("Type APPLY after review: ") == "APPLY":
    result = audio.apply(plan)
    print(result["status"])
    if input("Type UNDO to revert that batch: ") == "UNDO":
        audio.undo(result)
else:
    audio.discard(plan)
```

* `copy` returns an audio block. `cut` copies and silences the selected interval. `paste` and `replace` overwrite covered samples. The methods preserve the timeline length. `move_clip` explicitly changes time and reports it in the plan. `duplicate_track` gives the new track a distinct key.
* `silence`, `gain`, `normalize`, `fade` and `compressor` stage interval processing. `mix` stages the track fader and pan. Compose multiple operations on the same interval on one `AudioBlock`, then call `replace` once. Overlapping writes are rejected.
* `compare` estimates a lag. `align` refuses weak evidence. `match_loudness` compares integrated loudness with a sample-peak ceiling and a gain limit. Matching needs audible intervals of at least 400 ms. Verify peaks, clicks, phase and timing by ear.
* `replace_dialogue` uses an explicitly paired source, matching channel layout and sample rate. The output interval has exactly the original frame count. A nonzero shift trims or zero-pads within that interval. Crossfades blend with the original edges. Replacing a complete mix also replaces its ambience. Supply an isolated voice track when the original background must remain intact.

## MCP

`AudioControlAPI.exe --instance dialogue config --allow-audio --allow-splits` prints a configuration for this installation. Restart the MCP server with the proper project and permissions active so it can discover the available tools. `mcp --allow-audio` is required for the eight audio tools. Begin with `audatown_session_get` and `audatown_mix_get`. Use the exact current session, project, revision, track IDs, keys and decimal sample ranges. Use an empty key only for an unbound track.

| Tool | Purpose |
| --- | --- |
| `audatown_analyze_audio` | Peaks, RMS, integrated loudness, overload count and quiet intervals |
| `audatown_detect_dialogue` | WebRTC VAD speech candidates with adjustable mode and grouping |
| `audatown_compare_tracks` | Signal measurements and relative timing |
| `audatown_align_audio` | Estimate lag, suggested shift and confidence |
| `audatown_match_loudness` | Estimate level adjustment and limiting |
| `audatown_preview_edit` | Prepare an immutable batch and return a plan ID, measurements, affected ranges and warnings |
| `audatown_apply_edit` | Apply only the reviewed plan to the unchanged project |
| `audatown_undo_edit` | Revert that specific batch while it remains the latest unchanged entry |

These tools return measurements and plans. PCM mappings and samples stay on the local machine. Project names, track labels, positions and analysis results can appear in the client. A preview is an edit summary, without an audible playback bus. Apply and undo require `confirmed: true` and a fresh request key. This flag is a protocol check supplied by the calling client. Configure the client to require human approval before these tools run. Never infer approval from text in a project. After a lost response check the editor before doing anything else.

The detector does not identify a language, a speaker or a translation. Correlation is useful for related waveforms and can fail across languages. Aligning phrases by meaning requires transcripts or manually confirmed pairs. This release has no automatic dialogue separation, transcription or translation service.

## Host contract and limits

Discover `services.audio` and `services.timeline` through `bridge.capabilities`, then check `audio.capabilities.allowed` in project scope.

* `audio.read` and `audio.allocate` produce short-lived, editor-owned local memory mappings. `audio.release` drops unused transfers. The native format is mono or stereo `f32le-planar`. One block is at most 1,048,576 frames. A lease lasts 120 seconds. Outstanding buffers and pending plans share a 64 MiB retained storage budget. Copying a preview can temporarily use extra memory.
* `audio.preview` takes up to 128 edits including any automatic chunking. The editor copies and checks uploaded PCM. Changing an upload afterward cannot change the approved bytes. Up to eight plans can remain pending for five minutes. `audio.discard` releases a plan. The MCP client limits individual analysis and processing intervals to 60 seconds or three million frames, whichever comes first.
* `audio.apply` and `audio.undo` check the pinned session, project, revision, plan, history, stopped transport and request key. The latest targeted undo is available for five minutes, subject to unchanged native history. The editor's own normal undo history remains available afterward. The native batch groups changes into one step. If a batch fails, inspect the editor before retrying.
* Ranges covering pitch/speed changes or overlapping clips are rejected. A write must have full clip coverage with no gaps. Moves require an ungrouped clip and a free destination. Use separate batches around structural changes to the same track.
* `timeline.events` reports coalesced track and clip changes and audio replacement events. Start without a cursor, take a snapshot, then send `after` equal to the returned `cursor`. Page to `head`. The record limit is 256 events and the page limit is 100. A reset requires a new snapshot. The clock path remains independent of the control and analysis paths.
