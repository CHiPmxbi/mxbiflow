# CogMatrix sessions

A run from cogmote is recorded in CogMatrix when the experiment's `main` opens
`CogMatrix`. Without it, as for calibration or hardware tests, there is no session
and nothing uploads.

A recorded run is recorded by the rig itself, with the CogMatrix token
cogmoteGO serves on loopback (`mxbiflow.cogsoma.CogMatrix`). Opening `CogMatrix`
creates the session with `create_from_device`, using:

- every subject of the configuration;
- the protocol picked in cogmote and the experiment repository's git version
  as its implementation;
- the operator from the config.

When CogMatrix cannot be reached then, the run starts all the same and the session is
created after it.

After the run, `cogmatrix.finish(files, video)` ends the session and uploads to the
storage repository picked in cogmote the files `main` lists, then the camera recording.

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

A run that crashed uploads nothing and ends its session as `aborted`. The crash report
says where the data is on the rig, with the camera recording in `camera/`. CogMatrix
shows such a session as still waiting for data, so no analysis starts on it.

A completed run also uploads where each subject's next run starts, as it writes
back to cogmote, in `subject-configs.json`, one object keyed by subject ID, for the
record; CogMatrix does not interpret it.

A request that fails because of the network or a server error is tried again after 5,
15 and 45 seconds; files that already arrived are skipped. What CogMatrix refuses, such
as a file it has with other content, fails at once. The rig chooses the session's ID, so a
request whose answer was lost can be sent again without making a second session.

A run whose upload failed stays on the rig, and the device's subscribers get a critical
notification with the reason. No later run touches it: find the cause first, then upload
it by hand in the experiment's directory on the rig:

```bash
uv run python -m mxbiflow.cogsoma upload             # the runs CogMatrix does not have completely, and why
uv run python -m mxbiflow.cogsoma upload 20261216-7  # upload what CogMatrix lacks of one
```

After a power loss or a killed process nothing is sent: CogMatrix shows the session as
running until someone runs the command, which lists such runs too. It ends the session
as `aborted` and prints where the data is. The command only shares the run's record,
under `.mxbiflow/state/cogmatrix/`, with the experiment.

A run that cannot be recorded does not start: a configuration without a protocol,
repository, operator or CogMatrix address, or an experiment without a git version
refuses the run.

The rig's device must exist in CogMatrix before its runs are recorded: an
administrator creates it with the rig's cogmote code, and CogMatrix links each
session to the device of the token that created it. Until then CogMatrix refuses the
session of every run; the notification says the code to create, and the upload
command records the run once the device exists.

The rig needs a CogMatrix with the REST API for devices.

## Camera recording

With `camera` in the `cogsoma_config`, `Camera` records the rig's own camera during the game
loop (`mxbiflow.cogsoma.camera`). The run refuses to
start, with a critical notification and status 1, when MediaMTX cannot start
recording; then the session is ended as `aborted` first. MediaMTX serves the camera on path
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
