# Configuration

Example local `--config` file

```json
{
  "enable_audio": false,
  "unknown_animal_as": "Mira",
  "subjects": [{"name": "Mira", "rfid_tag": "0001", "config": {"stage": "idle"}}]
}
```

Configure at least one animal. Enable audio for auditory tasks.

## Subjects

Each subject has its name, exactly one RFID tag and its configuration.

`stage` and `progress` are where the subject's next run starts: `progress` is
`{"level": 2}` in a stage with levels and `null` in one without. `stages` maps a
stage name to the fields of that stage's configuration that differ for this
subject, its own defaults. CogMatrix keeps none of it.

A run never queries CogMatrix for animals: it takes the subjects of its
configuration.

RFID isn't reliable, and every animal at the device gets a task: a failed read
and a tag of no configured animal both run as `unknown_animal_as`, a required
parameter that names one of the configured animals. Trials during the fallback
are recorded under that animal and `rfid.log` keeps the reads. When a later read
gives a configured animal, the run moves to it at the end of the running trial.

## Hardware configuration

The device reads MXBIModel including `camera.capture_latency_ms` from `~/.config/mxbi/hardware.json`. Panel edits and explicit preset application require a matching file version. Reopen and compare after a conflict. Hardware cannot change during a run. Saving a preset or restoring a session leaves the device file untouched.

The speaker's frequency response table is part of it: `frequency_response_table`
maps a tone frequency to a master volume, entered as a table in the preset, and
stages read it from `mxbi.aplayer.frequency_response_table`. Without a table that
is `None`, and tones play at the volume of their unit. The panels of a
local run take the table from `~/.config/mxbi/frequency_response_table.json` when that
file exists.

cogmoteGO supplies the path to the local JSON file. The framework validates it before editing, preserves nested arrays, empty containers and null, and rejects decimals that cannot round-trip numerically. Completion serializes only the full experiment configuration.

## Optional camera

Configure the local rig with `"camera": {"source":"live","backend":"usb"}` or
`"backend":"rpiCamera"`. Omit the camera to run without one. A scene can call
`flow.mxbi.camera.set_overlay("Trial 12")` when a camera exists. Use only
non-sensitive monitor text. USB reads the atomically replaced
`~/.config/mediamtx/overlay.txt`. The Pi uses short printable ASCII text.
Starting and stopping recording never changes the overlay. Initialization
and exit clear it.

After entering Experiment, call `camera.start_recording()` on an idle fMP4
path. Closing the rig stops recording. After the run, `camera.export()`
or `mxbiflow.driver.export_recording(result.path)` remuxes each retained
segment to a separate MP4 with FFmpeg. Keep the hidden .camera-raw directory
and .camera.json for recovery. Never submit an incomplete export. File times
are approximate. The check allows 1.25 s at startup for a keyframe and 250 ms
between segments or at stop. These limits are monitoring heuristics, not
exposure guarantees.
