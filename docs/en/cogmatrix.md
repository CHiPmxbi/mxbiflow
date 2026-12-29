# CogMatrix sessions

Enable `cogmatrix.enabled` for device App B recording. Supply the actual subject IDs and start time at registration. Send the actual end time separately.

Set `cogmatrix.repository_id` when recording. The session keeps its explicit repository across retries. Device credentials stay on the rig.

Registration must be confirmed before readiness. A lost response requires reconciliation and abort under the same session ID. An outage after readiness leaves files for retry against that original session.

The author sets `experiment` once at startup, for example `run_experiment(scenes, parse_flags(), experiment="TouchTraining")`. With a custom loop, pass the same keyword to `init_gameloop`. The snapshot and run summary keep this name across stages.

Call `matrix.upload([path])` during play for finalized files. It returns false on transfer failure and keeps the failed paths for retry. After play, `matrix.end()` records the real end and sends it independently of transfers. Zero files are valid. Use `matrix.finish(files, video)` for result and camera transfers. Each file is verified independently. A conflicting file cannot overwrite an existing one or prevent unrelated uploads.

`files` are paths relative to the data directory, which the session gives:

| Path | What | Asset in CogMatrix |
| --- | --- | --- |
| `session.snapshot_path` | The session's snapshot, kept current during the run | `session.json` |
| `session.animal_data_path(animal) / stage / "result.jsonl"` | What a stage wrote with `DataLogger(..., name="result")` | `<animal>/<stage>/result.jsonl` |
| `session.screenshot_data_path` | A directory: every file in it | `screenshot/<file>` |

A directory is for files whose names are not known beforehand, such as a picture per
trial. An asset's name is the path without the date and session number; this needs a
CogMatrix that allows paths as data asset names. What is not
listed stays on the rig. A listed path that does not exist, such as of a stage an
animal did not play, is skipped and logged. A path outside this run's data raises.

An aborted session retains earlier uploads. Ending a run never seals its files.

The default result upload includes where each subject's next run starts, as saved
in the input file, in `subject-configs.json`, one object keyed by subject ID, for the
record; CogMatrix does not interpret it.

A request that fails because of the network or a server error is tried again after 5,
15 and 45 seconds; files that already arrived are skipped. What CogMatrix refuses, such
as a file it has with other content, fails at once. The rig chooses the session's ID, so a
request whose answer was lost can be sent again without making a second session.

A run whose upload failed stays on the rig, and the device's subscribers get a critical
notification with the reason. No later run touches it: find the cause first, then upload
it by hand in the experiment's directory on the rig:

```bash
uv run python -m mxbiflow.cogsoma upload             # retained sessions and outstanding work
uv run python -m mxbiflow.cogsoma upload 20261216-7  # retry pending work
uv run python -m mxbiflow.cogsoma upload 20261216-7 20261216/7/late.csv  # append a file
```

After a power loss, keep the record under `.mxbiflow/state/cogmatrix/`. Files can still be appended to a confirmed session without inventing an end time.

Git metadata is optional. The framework asks the SDK once at startup for the experiment checkout’s sanitized source URL, revision and dirty flag. Without Git the session omits `code`.

The `session.json` snapshot keeps the initial configuration in `config` and the launch script or module in `state.entry`. Final progress goes to the input file. Earlier snapshots can lack entry information. Confirmed legacy sessions resume under the same ID. Keep unconfirmed legacy records intact for reconciliation.

Both processes need `COGMATRIX_ENDPOINT`, `COGMATRIX_DEVICE_CLIENT_ID`,
`COGMATRIX_DEVICE_KEY_ID` and `COGMATRIX_DEVICE_KEY_FILE`. The key file holds
the device App's private Ed25519 key. Use an absolute path and restrict access
to the service account. A retry keeps the original endpoint, App ID, session
ID and timestamps. Changing the App or endpoint blocks the retry.

## Camera recording

With `record_video` enabled, `Camera` records the rig's own camera during the game
loop (`mxbiflow.cogsoma.camera`). The run refuses to
start, with a critical notification and status 1, when MediaMTX cannot start
recording. MediaMTX serves the camera on path
`live`; mxbiflow switches its recording on and off through MediaMTX's
loopback API (`PATCH /v3/config/paths/patch/live`). MediaMTX writes fMP4
segments to `~/recordings/live/` (`cagelab.cogmote`'s `mediamtx` role configures it).

At the end of the run mxbiflow exports the recording to standard MP4, without
re-encoding, through MediaMTX's playback server on `127.0.0.1:9996`: one file per
recorded timespan, named by its start, so that a stream gap gives several. A
timespan that would exceed 3 GiB is split, because MediaMTX corrupts MP4 files over
4 GiB. Each MP4 gets a WebVTT subtitle file with one cue per published trial (trial,
animal, `stage@level`, result). They upload to the session after its results as
`camera-<start>.mp4` and `.vtt`, and the segments are deleted once CogMatrix has them.
An experiment that does not record in CogMatrix calls `camera.export(video)`
instead, and a crashed run's `Camera` does the same when its `with` block ends: the exports stay on the rig in `<data root>/<date>/<session>/camera/`, for a quick look over
SSH, and MediaMTX's retention removes the segments.
A cue's time is the trial time minus the capture of the file's first frame: its
start minus `capture_latency_ms`, the delay from the camera to MediaMTX,
measured once by filming a millisecond clock.

The exports wait in the run's record under `.mxbiflow/state/cogmatrix/`, on top of
the segments until the upload ends, so a session needs about twice its recording in
free disk space. A failed export, for lack of disk or because the playback server is
off, shows in the run end steps and keeps the segments; the upload command exports again.
