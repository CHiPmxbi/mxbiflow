# mxbiflow

A framework for building multi-animal, multi-stage behavioral neuroscience experiments with touchscreen interfaces.

## Overview

mxbiflow provides the core infrastructure for cognitive and behavioral experiment scheduling. It handles the experiment lifecycle — from configuration wizards and session management to real-time scene rendering and data logging — so you can focus on designing your experiment logic.

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                       mxbiflow                          │
│                                                         │
│  Dialog Flow (PySide6)     Game Loop (pygame-ce)        │
│  ┌────────────────┐         ┌───────────────────┐       │
│  │ MXBIPanel      │         │ SceneManager      │       │
│  │ ExperimentPanel│ ──────▶ │   ├─ Scene A      │       │
│  └────────────────┘         │   ├─ Scene B      │       │
│                             │   └─ ...          │       │
│                             │                   │       │
│                             │ Scheduler         │       │
│                             │ DetectorBridge    │       │
│                             └───────────────────┘       │
│                                                         │
│  ConfigStore ◄──── JSON config files                    │
│  DataLogger  ────► session data output                  │
│                                                         │
│  Driver Layer                                           │
│  ┌───────────────────────────────────────────────────┐  │
│  │ RFID / Rewarder / Detector / Audio / Peripherals │  │
│  └───────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────┘
```

## Usage

Implement your experiment as a set of scenes, register them, and launch:

```python
from pathlib import Path

from mxbiflow import Scene, SceneManager, init_gameloop, set_base_path
from mxbiflow.cogsoma import (
    Camera,
    CogMatrix,
    Cogmote,
    RemoteSessionConfig,
    load_config,
    parse_flags,
    print_manifest,
    report_failures,
)
from mxbiflow.core.configuration import Configuration
from mxbiflow.infra.progress import Progress
from mxbiflow.models.session import Session
from mxbiflow.ui.run_end_window import FinishWindow, show_summary
from mxbiflow.utils.logger import setup_logging

STAGES: list[type[Scene]] = [Detect, Discriminate]


def files_to_upload(session: Session) -> list[Path]:
    files = [session.snapshot_path]
    for animal in session.animals:
        for stage in STAGES:
            files.append(
                session.animal_data_path(animal) / stage.name() / "result.jsonl"
            )
    return files


@report_failures
def main() -> None:
    # Prepare
    set_base_path(Path.cwd())
    setup_logging()
    scenes = SceneManager()
    scenes.register(STAGES)

    flags = parse_flags()
    if flags.manifest:
        print_manifest(scenes)
        return
    match load_config(scenes, flags.config):
        case Configuration() as config:
            run_local(scenes, config)
        case RemoteSessionConfig() as config:
            run_remote(scenes, config)
        case None:  # the panels were closed
            return


def run_local(scenes: SceneManager, config: Configuration) -> None:
    game = init_gameloop(scenes, config.session, config.hardware)
    with game:  # opens the rig and starts the session
        game.play()
    show_summary(game)


def run_remote(scenes: SceneManager, config: RemoteSessionConfig) -> None:
    experiment_config = config.experiment_config
    cogsoma_config = config.cogsoma_config

    # Prepare
    game = init_gameloop(scenes, experiment_config.session, experiment_config.hardware)
    progress = Progress()  # the steps after the run, of every service
    with (
        game,  # opens the rig and starts the session
        Cogmote(game, cogsoma_config.cogmote, progress) as cogmote,
        CogMatrix(
            game.session,
            cogsoma_config.cogmatrix,
            progress,
            title=f"{cogmote.device_name} session {game.session.session_id}",
        ) as cogmatrix,
        Camera(game, cogsoma_config.camera, progress) as camera,
    ):
        # Run
        cogmote.started()  # systemd: the run started
        game.play(
            trial_publisher=cogmote.trial_publisher,  # each trial goes to cogmote
            remote_control=cogmote.remote_control,  # cogmote's commands
        )

        # Finish
        cogmote.finishing()  # cogmote: the summary and the steps after the run
        with FinishWindow(game, progress):  # optional: on the rig's screen too
            video = camera.stop()
            cogmote.finish()
            cogmatrix.finish(files_to_upload(game.session), video)


if __name__ == "__main__":
    main()
```

There are two layers (#350). **mxbiflow** runs an experiment from a complete
configuration, `session` and `hardware`. It does not know where that came from or
where the data goes. **`mxbiflow.cogsoma`** does both for a run started through
cogmote, and the experiment's `main` uses it in the open: which data uploads, and
what happens after the run, is written there. Nothing else in mxbiflow imports it
(`tests/test_cogsoma_boundary.py`): `python -m mxbiflow` runs from the panels or a file on
this machine alone, and `python -m mxbiflow.cogsoma` is the same with cogmote.

`load_config` takes the configuration from one source, picked once:

- **From a file**: `uv run main.py --config <path>` takes the whole configuration
  only from that file, without any dialog. cogmoteGO writes the file when cogmote
  starts the run; a copy of it starts the same configuration again (see
  [Configuration](#configuration)).
- **Started by hand**: `uv run main.py` opens the wizard: the device panel, then
  the experiment panel. The device panel keeps a configured serial port it does
  not find and waits: plug the reader in, choose another port or disable the
  detector. A screen size the display does not report is marked, but runs.
  - **Offline**, the default: the panels and the run use the experiment's own files
    only, never cogmoteGO or CogMatrix (cogmoteGO is only asked whether someone is
    signed in).
  - **Signed in**: **Sign in** on the device panel opens a dialog with a code and a
    QR code; cogmoteGO runs the operator's sign-in with their own account, which
    lasts until someone signs out. Both panels then read and save the device's
    configuration in cogmote as the operator: the hardware preset, the run
    settings, and which CogMatrix subjects take part with their stage and level.
    **Save** and **Continue** save all of it in one request or nothing. The
    operator is the experimenter and the CogMatrix session's operator, and the run
    is then a run from cogmote in every other way. A sign-in cogmoteGO already
    holds counts; whoever does not want it signs out.

`init_gameloop` checks the configuration against the hardware and the registered
stages (`mxbiflow.validation`) and puts the run's parts together. `with game` opens the
window and the hardware, then starts the session, which gives the run its number. The rig
closes and the session ends as soon as `game.play()` returns or fails, or when the block
ends before it, such as when a service refuses the run.

A local run has a `Configuration` and a run from cogmote a `RemoteSessionConfig`, which
`main` runs with `Cogmote`. `game.play()` gets what connects the run to cogmote:
without `trial_publisher` cogmote shows no trials, without `remote_control` it can send
no commands.

`main` opens the services in the same `with` statement, after `game`: they need the
session's number. When its block ends with an error,
each service cleans up after itself, the last opened first: `Camera` stops and exports
the recording, `CogMatrix` ends the session as `aborted`, and `Cogmote`
shows the device as failed and sends a crash report. A block that ends without the
service's `finish()` is a crash too. Nothing is uploaded or written back: the data stays
on the rig, where a person decides whether it is worth keeping.

`@report_failures` then tells the outside: a run that does not start
(`mxbiflow.errors.RunRefused`) is logged, its reason goes to systemd and, for a run
cogmote started (with `--config`), to the device's subscribers, and it exits with
status 1; a crash is logged, its reason goes to systemd, and it is raised again.

### Local run

`uv run main.py`, not signed in, opens the wizard: the MXBI panel edits the
hardware, the experiment panel the session. A local run needs no cogmoteGO, cogmote or
CogMatrix, for developing and testing an experiment on your own machine.

The panels start from the last run on this rig, also when cogmote started it:
`game.play()` saves every run's configuration in `config/run.json` when it starts, and
again after the run with the animals' progress. `cogsoma_config` is not part of it, so a local
run never uploads or reports. The other way does not exist: cogmote does not learn of a
local run, and its next run overwrites the file, with the progress cogmote knows.

| What | Where |
| --- | --- |
| Configuration: session and hardware | `<experiment>/config/run.json` |
| Experimenters and animals | `~/.config/mxbi/db.json` |
| Wizard settings | `<experiment>/config/mxbi_panel.json` |
| Frequency response table | `~/.config/mxbi/frequency_response_table.json` |

`db.json` lists the experimenters and maps each RFID tag to an animal's name;
the experiment panel saves only animals listed there. It is the rig's copy of the
animals in CogMatrix, for when that is out of reach. A run from cogmote adds its
animals and experimenter, and the panels add the animals CogMatrix offers to a
signed-in operator. CogMatrix wins: an animal replaces those with its name or its
tag. Nothing is removed, so an animal deleted in CogMatrix stays until you delete it. An animal has exactly one
RFID tag: a name under more than one tag refuses the run.

```json
{ "experimenter": ["me"], "animals": { "0001": "Mira", "0002": "Kiwi" } }
```

The run makes no request to cogmoteGO: no status, trials, summary, command
proxy, CogMatrix session or upload, camera recording, report or notification.
A crash, or any of these files that exists but is invalid, is logged and the process exits; nothing replaces an invalid file with
defaults. Fix or delete it. Trial data still goes to `<experiment>/data` and the run end window
shows the summary.

Each stage is a `Scene`. mxbiflow creates one for every trial and gives it the run's
`MXBIFlow`, which has the session, the hardware and the timer; `Scene` keeps it as
`self._mxbiflow`:

```python
class MyScene(Scene):
    def __init__(self, mxbiflow: MXBIFlow) -> None:
        super().__init__(mxbiflow)
        self._animal = self._mxbiflow.session.require_current_animal()

    def start(self) -> None: ...
    def quit(self) -> None: ...
    def handle_event(self, event: Event) -> None: ...
    def update(self, dt_s: float) -> None: ...
    def draw(self, screen: Surface) -> None: ...
```

## Logging

mxbiflow never configures logging on import. For a batteries-included
setup, enable the optional `log` extra and call `setup_logging()` once,
then use loguru directly:

```shell
uv add "mxbiflow[log] @ git+https://github.com/CHiPmxbi/mxbiflow.git@<commit>"
```

```python
from loguru import logger
from mxbiflow.utils.logger import setup_logging

setup_logging(level="DEBUG", log_file="log/mxbi.log")

logger.info("session started: {}", session_id)
```

`setup_logging()` wires mxbiflow's records into loguru and configures its
sinks (stderr, plus an optional rotating, JSON-serialized file log).
Because loguru's logger is a global singleton, the `logger` you import
above is the configured one — no instance is returned. The CLI
(`python -m mxbiflow`) enables this setup automatically.

RFID tags, errors, and identity changes also go to a separate `rfid.log`
beside the main log, with the same rotation and retention settings. Pass
`rfid_log_file="log/custom-rfid.log"` to choose its location or
`rfid_log_file=None` to disable it. With `log_file=None`, no RFID file is
created unless an explicit RFID path is supplied.

The fusion detector waits for RFID after the beam is broken (defaults:
50 ms polling, 10 s timeout). After the timeout it reports an unknown
animal and keeps scanning until identification or departure. A late
identification emits `ANIMAL_IDENTIFIED`; the scheduler applies the new
identity after the current trial ends. Existing trial data stays with
the previous animal. The first confirmed identity is fixed until departure.

Without loguru, the library stays silent: you can handle mxbiflow's
records with your own standard-library handlers instead.

## Trial status

After each trial, a scene reports the result once:

```python
self._mxbiflow.publish_trial(result, correct=is_correct)
```

mxbiflow patches the device status in cogmoteGO (animal and `stage@level`, or only the
stage when it has no levels)
so the cogmote device page shows the run live, and publishes the record to the `trials` broadcast. An event
holds the trial's context at the top level (`trial_id`, `animal`, `stage`,
`level`, `correct`, the rest of `AnimalBaseInfo` and `session_id`) and the
record under `record`, without the record's `AnimalBaseInfo` field, which is
the top level's source. From the record model mxbiflow also derives the hint
for cogmote's live data table and publishes it to `trials.schema`
(`mxbiflow.cogsoma.cogmote.trial_event`): field `title`, and `unit`, `decimals` and
`COLUMN` (a default column) in `json_schema_extra`:

```python
from mxbiflow.models import COLUMN

response_latency_ms: float | None = Field(
    None,
    title="Reaction time",
    json_schema_extra={"unit": "ms", "decimals": 0, **COLUMN},
)
```

A plain mapping is still accepted and published as is, without a record
hint. Pass
`correct=None` for trials that should not count toward accuracy. Requests
run on a background thread; when cogmoteGO is unreachable they are logged
and dropped, and the game loop carries on. The device goes back to `idle`
when the game loop quits.

[docs/cogmote.md](docs/cogmote.md) lists everything an experiment and cogmote send
each other, and the rules both sides keep.

## Configuration

mxbiflow takes one configuration, complete enough to run the experiment once
(`mxbiflow.core.configuration.Configuration`).

```json
{
  "session": {
    "experimenter": "Ada",
    "subjects": [
      {
        "name": "Mira",
        "rfid_tag": "0001",
        "config": {"stage": "final", "progress": {"level": 1}, "stages": {"final": {"p1": 0.4}}}
      }
    ],
    "unknown_animal_as": "Mira",
    "stage_configs": {}
  },
  "hardware": {
    "rewarders": [{"type": "mock", "enabled": true}],
    "detectors": [{"type": "mock", "enabled": true}]
  }
}
```

- `session` is `SessionConfig` (`mxbiflow.models.session_config`): the subjects, the
  settings of the run, such as `max_fps` (30 by default), and in `stage_configs` the configuration of each stage that
  doesn't use the default of its `config.json`. A subject's `id` is its CogMatrix
  ID, which mxbiflow itself does not read.
- `hardware` is `MXBIModel` (`mxbiflow.driver`).

cogmote sends a `RemoteSessionConfig` (`mxbiflow.cogsoma`): this configuration as
`experiment_config`, and `cogsoma_config` for the services. `python -m mxbiflow.cogsoma schema`
prints its JSON Schema. A file without `cogsoma_config` is a local run; there is no other switch.

```json
{
  "experiment_config": {"session": {}, "hardware": {}},
  "cogsoma_config": {
    "cogmote": {"configuration_id": "…", "revision": "…", "device_name": "rig-3", "send_report": false},
    "cogmatrix": {
      "url": "https://matrix.example/api/graphql",
      "operator": {"issuer": "…", "subject": "…"},
      "protocol": {"id": "…", "name": "…"},
      "repository": {"id": "…", "name": "…"}
    },
    "camera": {"capture_latency_ms": 40}
  }
}
```

Each part of `cogsoma_config` is for the object of the same name in `main`. `camera` is `null` to not
record. `CogMatrix` needs every subject's ID and all four of its fields, and refuses the run otherwise. cogmote fills in the fields that
are `readOnly` in the schema, the operator the others.

mxbiflow checks all of it before the run starts, and a run that doesn't fit does not
start: every registered stage's configuration, each subject's own defaults merged over
it, that each subject's progress fits its stage, every stage name, and unknown
fields, which are refused and not ignored.

In cogmote, operators edit the same configuration. The fields with a marker get a
picker and all others are JSON: `x-mxbi-stage` names a registered stage,
`x-mxbi-subject` one of the configuration's subjects, and `x-cogmatrix` a CogMatrix
record.

Each subject has its name, exactly one RFID tag and its configuration (#307):

`stage` and `progress` are where the subject's next run starts: `progress` is
`{"level": 2}` in a stage with levels and `null` in one without. `stages` maps a
stage name to the fields of that stage's configuration that differ for this
subject, its own defaults. CogMatrix keeps none of it.

During a run the scheduler moves the stage, the stage moves the level, and the
experiment changes a stage's configuration for an animal with a typed object:

```python
config = for_animal(TouchConfig, TouchscreenTraining.config_document(session), name)
session.set_stage_config(config.model_copy(update={"reward_ms": 80}))
```

`set_stage_config(new_config, *, animal=None, stage=None)` takes the current
animal and stage by default, raises `TypeError` unless `new_config` is an
instance of the stage's `config_model`, and keeps the fields that differ from
the stage default as the animal's own defaults. A completed run writes every
animal's configuration back: a run from cogmote sends its whole session to cogmote
through cogmoteGO (`PUT /run/config`), the first step after the run, and every run to
`config/run.json`. An aborted or crashed run writes
nothing back, so the next run starts where it did.

A run never queries CogMatrix for animals: it takes the subjects of its
configuration.

RFID isn't reliable, and every animal at the device gets a task: a failed read
and a tag of no configured animal both run as `unknown_animal_as`, a required
parameter that names one of the configured animals. Trials during the fallback
are recorded under that animal and `rfid.log` keeps the reads. When a later read
gives a configured animal, the run moves to it at the end of the running trial.

A run from cogmote is one session: it takes the configuration once, from the
`--config` file or from the panels' last save. It never asks cogmoteGO for the
configuration afterwards, and never merges it with a local file or falls back to one. When the run cannot start, it sends the reason as a critical
notification and exits with status 1. Each run clears the `trials` broadcast first,
so the cogmote views do not replay the previous run.

Run it as a systemd user service that cogmoteGO allows (`services` in its config), so
Start and Stop in cogmote control it. With `Type=notify` and `NotifyAccess=all`
(`uv run` starts Python as a child process), `systemctl start` waits until the game
loop is about to play: mxbiflow then sends `READY=1`, or, when the run does not start,
its reason as `STATUS=` before it exits with status 1 (`mxbiflow.cogsoma.systemd`).
Without `NOTIFY_SOCKET` it sends nothing. SIGTERM ends the game loop like the quit
command, so a stopped run is still ended and uploaded; before the game loop plays it
ends the process.

## Hardware configuration

The rig hardware (screen size, rewarders, detectors, eye trackers; the
`MXBIModel` in `mxbiflow.driver`) belongs to the device, not to an experiment.
cogmote keeps named hardware presets per device and sends the current one as
`hardware`. In a local run it is in `config/run.json`, which the wizard's device
panel edits. The device name in cogmote names the rig in report and CogMatrix
session titles.

The speaker's frequency response table is part of it: `frequency_response_table`
maps a tone frequency to a master volume, entered as a table in the preset, and
stages read it from `mxbi.aplayer.frequency_response_table`. Without a table that
is `None`, and tones play at the volume of their unit. The panels of a
local run take the table from `~/.config/mxbi/frequency_response_table.json` when that
file exists.

## Experiment manifest and stage configurations

`--manifest` (`uv run main.py --manifest`) prints the experiment's manifest as
JSON and exits without a window, hardware or run. Deploying writes it to the
experiment's entry, and cogmote reads it for its pickers and editors. It holds
`manifest_version`, `framework: mxbiflow`, the name and version from
`pyproject.toml`, the JSON Schemas of `session`, `hardware` and `cogsoma_config`, and the stages in
registration order with their name, title, description, levels, configuration schema
and template, the default in `config.json`. The schemas are as pydantic writes them,
with `$ref`.

## What an experiment gets by default

An experiment written with mxbiflow declares nothing to be deployed and started
(cagelab/cogmote ADR 0005). Its framework gives the defaults:

| | Command |
| --- | --- |
| install | `uv sync --locked` |
| manifest | `uv run --locked main.py --manifest` |
| run | `uv run main.py --config {config}` |

Deploying replaces `{config}` with the path of the file cogmoteGO writes before
it starts the run; a run command without it fails the deploy.

To change one, put a `cogmote.yaml` in the repository's root. It overrides what it
names, as an argument list that doesn't go through a shell:

```yaml
run: [uv, run, --locked, main.py, --config, "{config}"]
```

`manifest` may also be the path of a committed file instead of a command, as a string.

Changing a command takes a commit and a deploy, so what runs is always a commit.

A stage describes itself with class attributes:

```python
class TouchConfig(StageConfig[TouchLevel]):
    reward_duration_ms: int = Field(
        gt=0, title="Reward duration", json_schema_extra={"unit": "ms"}
    )


class TouchscreenTraining(Scene):
    title = "Touchscreen training"
    description = "Touch a single target at the centre."
    config_model = TouchConfig
    config_template = Path(__file__).parent / "config.json"
```

`StageConfig[LevelT]` gives each stage its fixed fields plus
`levels: tuple[LevelT, ...]`. A level is a
`StageLevel` with the fields you add; its `id` is 1, 2, 3, … in order, anything else is
refused, and `config.level(2)` returns a level:

```json
{"default": {"reward_duration_ms": 100, "levels": [{"id": 1, "target_size": 0.4}, {"id": 2, "target_size": 0.3}]}}
```

`config.json` maps `"default"` to the stage configuration and nothing else: an
animal's own defaults are in its configuration (`SubjectConfig.stages`), and a
template with other entries is refused. They hold only the fields that differ
and are merged over the default before validation:
`for_animal(TouchConfig, TouchscreenTraining.config_document(session), name)`.
Levels merge by `id`, so `{"levels": [{"id": 2, "target_size": 0.35}]}` changes one field of
level 2; every other list is replaced as a whole.
A stage without levels may use any pydantic model as `config_model`.

A stage that moves animals from level to level also says `progress = Levels`
(`mxbiflow.models.levels`); one without it has no levels. It needs the level table, and
registering a stage with only one of the two is an error. The scene reads and changes the
animal's level itself:

```python
class TouchscreenTraining(Scene):
    config_model = TouchConfig
    config_template = Path(__file__).parent / "config.json"
    progress = Levels

    def __init__(self, mxbiflow: MXBIFlow) -> None:
        super().__init__(mxbiflow)
        animal = mxbiflow.session.require_current_animal()
        self._levels = animal.current_stage.require_levels()  # self._levels.level

    def quit(self) -> None:
        if self._passed():
            self._levels.level_up(last_level=self._config.last_level)
```

`level_up` and `level_down` return `False` and change nothing at the last and the first
level. An animal starts at level 1 in a stage it was not in during the run; only the
progress in its current stage is kept for the next run.

`config_document(session)` returns under `"default"` the stage's configuration in the
run's `stage_configs`, else the template's, with each animal's own defaults for the stage under its name, as
`set_stage_config` last changed them.

## CogMatrix sessions

A run from cogmote is recorded in CogMatrix when the experiment's `main` opens
`CogMatrix`. Without it, as for calibration or hardware tests, there is no session
and nothing uploads.

A recorded run is recorded by the rig itself, with the CogMatrix token
cogmoteGO serves on loopback (`mxbiflow.cogsoma.CogMatrix`). When the game
loop starts, mxbiflow creates the session with `create_from_device`, using:

- every subject of the configuration;
- the protocol picked in cogmote and the experiment repository's git version
  as its implementation;
- the operator from the config.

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
CogMatrix that allows paths as data asset names (cagelab/cogmatrix#309). What is not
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

## Run end

`cogmote.finishing()`, right after `game.play()`, shows the run ending in cogmote. Then
`main` finishes each service it opened, in the order it wants; what that takes is the
service's own business:

- `cogmote.finish()` saves where each subject's next run starts in cogmote, then sends
  the session report when `send_report` asks for it, however the run ended (cogmote's
  Stop, `q` on the rig, or SIGTERM);
- `cogmatrix.finish(files, video)` ends the session and uploads.

Finish cogmote first: the subjects' progress is then safe before a long upload. Each
call returns once its steps are done, without a confirm step (cagelab/cogmote#424), and
a failed step does not stop the next ones. Both show as one run end: `main` makes one
`Progress` and gives it to every service it opens. cogmote shows it from
`cogmote.finishing()` until the `with` block of `Cogmote` ends:

- the run summary (per animal: trials, accuracy, duration, stage levels) goes to
  cogmoteGO's `run-summary` broadcast;
- the steps of every service go to the device status as `steps`, with
  `state: finishing`, then `failed` when a step failed, else `idle`;

cogmote shows both. `with FinishWindow(game, progress):` around the `finish` calls also
shows them on the rig's own screen, and 15 seconds longer when the block ends without an
error. Without it the rig shows nothing after the game, and the run ends as soon as the
steps are done.

After a local run, `show_summary(game)` shows the summary for 15 seconds, with a button
to close it and one to stop the countdown. `FinishWindow` has none, since an animal may
touch it.

The next run clears the steps and the summary. A crash marks the status `failed`
with a failed `run` step.

## Reports

Crash reports (`mxbiflow.cogsoma.cogmote.crash_report`) and "run not started"
notices are plain-text notifications sent through cogmoteGO's
`POST /notifications`, cut to the 10 KB limit.

The daily session report is a structured report sent with pymoteGO's
`Reports.send` through cogmoteGO's `POST /reports`: its title, the session
stats, a table of the animals and the session details, the same for every
experiment. cogmote shows it on the device's report page and emails subscribers
the blocks with a link there. Analysis belongs in the CogMatrix analysis
pipelines, not in the report.

## Installation

mxbiflow is no longer published to PyPI; depend on it through a git source
pinned to a commit:

```shell
uv add "mxbiflow @ git+https://github.com/CHiPmxbi/mxbiflow.git@<commit>"
```

Two of its dependencies (pymoteGO, cogmatrix-python) are private git
repositories, so the installing machine needs read access to them. CI on a fork
reads them with a `CAGELAB_TOKEN` secret, a token of an account with that access.

Hardware interfaces and drivers are available under `mxbiflow.driver`:

```python
from mxbiflow.driver import MXBI, MXBIModel
from mxbiflow.driver.detector import DetectorEvent
from mxbiflow.driver.eyetracker import Eyetracker, EyetrackerPlugin
```

An `eyetracker` is configured through the optional `eyetrackers` list of
the hardware configuration (for example `{"type": "mock", "id": 0, "enabled": true}`)
and read by a scene through `self._mxbiflow.mxbi.eyetracker`, which is `None`
when no eyetracker is configured. mxbiflow itself has only the `mock` tracker;
real trackers come from plugin packages, which add their configuration `type`
through the `mxbiflow.eyetrackers` entry point group (see
[docs/eyetracking.md](docs/eyetracking.md#plugins)). The mx-eye tracker is the
private `mxbiflow-mx-eye` package: an experiment that uses it depends on that
package, and a hardware configuration naming a `type` no installed plugin
provides fails to load.

Scenes consume gaze once per frame through `self._mxbiflow.eye_sample`, which
is `None` when no usable sample is available. See
[docs/eyetracking.md](docs/eyetracking.md) for the data flow, the `None`
semantics and a per-frame example.

The former `pymxbi` package is now part of mxbiflow. Replace imports such as
`pymxbi.detector` with `mxbiflow.driver.detector`; no compatibility namespace
is installed.

## Requirements

- Python 3.14+
- pygame-ce and PySide6
