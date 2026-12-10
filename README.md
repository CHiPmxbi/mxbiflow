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

from mxbiflow import SceneManager, set_base_path
from mxbiflow.run import run_experiment
from mxbiflow.utils.logger import setup_logging

set_base_path(Path.cwd())
setup_logging()

scene_manager = SceneManager()
scene_manager.register([IDLE, Detect, Discriminate])

run_experiment(scene_manager, max_fps=120)
```

`run_experiment` runs the wizard, plays the session, finishes the run (see
[Run end](#run-end)) and reports crashes. With `--from-cogmote` on the command line
(`uv run main.py --from-cogmote`, or `mxbiflow run --from-cogmote`) it starts
from the cogmote configuration instead, without any dialog. The building
blocks (`run_wizard`, `init_gameloop`) stay
available for custom flows.

### Starting without `--from-cogmote`

`uv run main.py` opens the wizard. Its first panel has an **Offline** checkbox,
remembered in `config/mxbi_panel.json`, which picks one of two modes.

**Online** (off) reads cogmote through cogmoteGO: the hardware preset is synced
to `~/.config/mxbi/mxbi.json` and the animals come from the experiment
configuration. Without configured animals, because cogmoteGO is unreachable or
nothing is configured, Continue and Save refuse and say why.

**Offline** (on) needs no cogmoteGO, cogmote or CogMatrix, for developing and
testing an experiment on your own machine:

| What | Where |
| --- | --- |
| Hardware | `<experiment>/config/mxbi.json` |
| Session | `<experiment>/config/session.json` |
| Experimenters and animals | `~/.config/mxbi/db.json` |
| Wizard settings | `<experiment>/config/mxbi_panel.json` |
| Frequency response table | `~/.config/mxbi/frequency_response_table.json` |

`db.json` lists the experimenters and maps each RFID tag to an animal's name:

```json
{ "experimenter": ["me"], "animals": { "0001": "Mira", "0002": "Kiwi" } }
```

The run makes no request to cogmoteGO: no hardware sync, status, trials,
summary, command proxy, CogMatrix session or upload, report or notification. A
crash is logged and raised. Trial data still goes to `<experiment>/data` and the
run end screen shows the summary.

Toggling the checkbox reloads the panel from the matching file, and neither
hardware file changes until Save or Continue.

Each scene implements `SceneProtocol`:

```python
class MyScene:
    _running: bool
    level_table: dict[str, list[int]] = {"default": [1, 2, 3]}

    def start(self) -> None: ...
    def quit(self) -> None: ...
    @property
    def running(self) -> bool: ...
    def handle_event(self, event: Event) -> None: ...
    def update(self, dt_s: float) -> None: ...
    def draw(self, screen: Surface) -> None: ...
```

### Trials

A stage whose scene is one trial subclasses `TrialScene`, and the framework keeps the
trial's life cycle. The scheduler makes an instance for each trial of the animal's
stage; the instance counts the trial, and when it ends the framework records it in
`<stage>/result.jsonl`, publishes it, settles the level and cancels the trial's timers
and sounds, in that order.

```python
class Touch(TrialScene):
    def begin(self) -> None: ...          # start the trial
    def end(self) -> None: ...            # stop what it started; called once
    def record(self) -> BaseModel: ...    # asked once, after settling
    def settlement(self) -> RateSettlementConfig | CountSettlementConfig | None: ...
    # handle_event, update and draw run the trial: self.resolve(correct), self.finish()
```

- `self.info` is the animal's stage, level and trial numbers when the trial started;
  `self.correct`, `self.aborted` and `self.action` are set before `record()` is asked.
- `resolve(correct)` gives the outcome as soon as it is known; `correct=None` leaves the
  trial out of accuracy and of the level's counts. `finish()` ends the trial, after the
  reward and the inter-trial interval if the trial has them.
- A trial the framework ends (the animal left, the run ended) before it is resolved is
  aborted: recorded and published with `aborted` set, and not settled. A resolved one is
  settled as if it had finished.
- Levels count from 1. The counts a rule settles on are the session's
  (`StageState.level_counted` and `level_correct`), and start again at every level
  change, a manual one included. Without `settlement()` the level stays.
- `decide()` and `move()` can be overridden for a rule of the stage's own.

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
get_mxbiflow().publish_trial(result, correct=is_correct)
```

mxbiflow patches the device status in cogmoteGO (animal, `stage@level`,
trial count and accuracy for this session) so the cogmote device page shows
the run live, and publishes the record to the `trials` broadcast. An event
holds the trial's context at the top level (`trial_id`, `animal`, `stage`,
`level`, `correct`, the rest of `AnimalBaseInfo` and `session_id`) and the
record under `record`, without the record's `AnimalBaseInfo` field, which is
the top level's source. From the record model mxbiflow also derives the hint
for cogmote's live data table and publishes it to `trials.schema`
(`mxbiflow.models.trial`): field `title`, and `unit`, `decimals` and
`COLUMN` (a default column) in `json_schema_extra`:

```python
from mxbiflow.models import COLUMN

response_latency_ms: float | None = Field(
    None, title="Reaction time", json_schema_extra={"unit": "ms", "decimals": 0, **COLUMN}
)
```

A plain mapping is still accepted and published as is, without a record
hint. Pass
`correct=None` for trials that should not count toward accuracy. Requests
run on a background thread; when cogmoteGO is unreachable they are logged
and dropped, and the game loop carries on. The device goes back to `idle`
when the game loop quits.

## Experiment configuration in cogmote

Operators configure a run in cogmote instead of the wizard: the cage's
subjects (`subjects`) with stage and level, and the parameters. The form is generated from
the JSON Schema of `mxbiflow.models.ExperimentConfig`, which
`mxbiflow schema` prints and the experiment manifest carries as its `session`
setting. Fields marked `x-mxbi-stage` name a registered stage and get a
stage picker, fields marked `x-mxbi-subject` name one of the configuration's
subjects and get a subject picker, and each object lists its property order in
`x-mxbi-order`.
cogmote fills in each animal's CogMatrix name and RFID tags and sends the
configuration to the rig with the device config.

The rig never queries CogMatrix for animals: the wizard offers the animals of
this configuration, read from cogmoteGO with `get_config()`, with their RFID
tags (`mxbiflow.infra.cogmote_config.read_experiment_config`).

RFID isn't reliable, and every animal at the device gets a task: a failed read
and a tag of no configured animal both run as `unknown_animal_as`, a required
parameter that names one of the configured animals. Trials during the fallback
are recorded under that animal and `rfid.log` keeps the reads. When a later read
gives a configured animal, the run moves to it at the end of the running trial.

A headless run (`--from-cogmote`) is one session: it writes the session
configuration from cogmote and starts the game loop, as the wizard does. An
animal keeps its local stage and level from earlier runs until an operator
changes them in cogmote. A configuration that cannot start, for example a stage
the experiment does not register, is sent as a critical notification and the
process exits with status 1. Run it as a systemd user service that cogmoteGO
allows (`services` in its config), so Start and Stop in cogmote control it;
SIGTERM ends the game loop like the quit command, so a stopped run is still
ended and uploaded. Each run clears the `trials` broadcast first, so the
cogmote views do not replay the previous run.

## Hardware configuration

The rig hardware (screen size, rewarders, detectors, eye trackers; the
`MXBIModel` in `mxbiflow.driver`) belongs to the device, not to an experiment.
cogmote keeps named hardware presets per device and sends the current one
under `hardware` in the device config. At each online start, wizard or headless,
mxbiflow copies it to `~/.config/mxbi/mxbi.json`, which every experiment on the
rig reads and the wizard's MXBI panel edits
(`mxbiflow.infra.hardware_config`). When cogmote has no preset or cogmoteGO is
unreachable, that file is used as it is; an experiment's old
`config/mxbi.json` is moved there once if the device has none. Without any
hardware configuration the run does not start. The device name in cogmote
names the rig in report and CogMatrix session titles.

The speaker's frequency response table is part of it: `frequency_response_table`
maps a tone frequency to a master volume, entered as a table in the preset, and
stages read it from `mxbi.aplayer.frequency_response_table`. Without a table that
is `None`, and tones play at the volume of their unit. Offline, the table comes
from `~/.config/mxbi/frequency_response_table.json` instead.

### Sounds and delays

`mxbi.aplayer` plays on one output stream, opened when the run starts and kept open,
and mixes the sounds that play together. The stream has one format (`audio` in the
hardware configuration: `sample_rate_hz`, empty for the device's own, and `channels`);
a sound is converted to it once, before it is played, so a file of any sample rate,
sample type and channel count plays:

```python
click = aplayer.load(CLICKER_PATH)        # read and converted, once
task = aplayer.play(click, gain=0.5)      # starts with the output's next block
task.on_done(lambda result: ...)          # FINISHED, CANCELLED or ERROR
task.cancel()
```

A `Sound` is samples (`mxbiflow.driver.audioplayer`): `read_sound` reads a file,
`tone_train` joins generated tones, `aplayer.prepare` converts either to the output's
format. `play` refuses a sound in another format rather than convert it during a
trial. Sounds that are too loud together are clipped, with a warning in the log.

A delay of `mxbiflow.timer` is the same `Task` (`mxbiflow.task`):
`timer.after(delay_ms=500, callback=...)` and `timer.every(...)` give one that can be
cancelled and tells when it is done. Callbacks of both run on the game loop's thread.
A trial's delays and sounds are cancelled when it ends.

## Trial state machines

A stage's trial can be a state machine: states with instructions done when they are
entered and left (take an output high or low, start a timer, show or play a stimulus),
and transitions on events (a touch, an input's edge, a timer that is done). The
machine is data in cogforge's experiment format, which has the trial only: a stage
is a machine and the outcomes of its states. Which values a trial gets and how an
animal moves between levels is the stage's Python, as in any stage.

One scene instance is one trial (`mxbiflow.statemachine`). The machine is evaluated
once per frame: timers, sounds and outputs have one-frame resolution, timed edges of
an output included, and GPIO input edges keep their own time. Every change of an output
is given to the rig in order, so a pulse shorter than a frame is not lost. `models.py` is generated from cogforge's JSON Schema
(`uv run datamodel-codegen` after copying a new `experiment.schema.json`). The runner is
the reference for how a trial runs: cogforge's editor runs its trials in it, and the
conformance cases (`tests/fixtures/conformance/cases.json`) hold what it gives, for other
implementations to check against. When the meaning changes on purpose, write them again
with `uv run python -m mxbiflow.statemachine.conformance tests/fixtures/conformance/cases.json`.

- **Channels**: the experiment only names them; the wiring is the rig's, under
  `channels` in the hardware configuration (`mxbiflow.driver.channels`):

  ```json
  "channels": {
    "inputs": {
      "beam": {"type": "detector", "id": 0},
      "lick_left": {"type": "gpio", "pin": 17, "bounce_ms": 5}
    },
    "outputs": {
      "reward": {"type": "rewarder", "id": 0},
      "laser": {"type": "gpio", "pin": 27}
    }
  }
  ```

  A `detector` input is high while that detector sees an animal; a `gpio` input is a
  pin (`pull_up`, or `pull_up: null` with `active_high` for a pin without a resistor),
  and its edges carry the time they happened, so a lick shorter than a frame is not
  lost. A `rewarder` output runs the rewarder while it is high; a `gpio` output drives
  its pin. A stage that uses a channel the rig does not wire fails with the channel's
  name before its first trial starts. The touchscreen needs no wiring: a touch is
  `<stimulus>.touch` or `screen.touch`.
- **Screen**: a stimulus's centre is a fraction of the screen as the animal sees it,
  and its size is pixels or a fraction of the screen's width. The rig's `screen_size`
  counts; the experiment's own screen is only cogforge's reference, and says whether
  the layout is upright: when it is and the rig's framebuffer lies on its side, the
  frame is drawn turned, as the idle scene's picture is. A stimulus that does not fit
  the rig's screen, or a centre outside it, stops the run with the stimulus's name.
- **Errors**: a machine's error ends its trial at once with every output low: a loop
  (more than 64 state entries at one instant), `start` on a running timer, a timed edge
  whose time is not ahead, a target that is no state. It is logged and is the record's
  `error`.
- **Records**: one line per trial in `<animal>/<run>/<stage>/result.jsonl`: cogforge's
  `trial`, `stage`, `values`, `outcome`, `error`, `states` and `events`, and mxbiflow's
  `animal`, `level`, `action` and `extra`. A trial stopped because the animal left or
  the run ended is recorded; it is settled once a state has decided its outcome (the
  animal leaving during the time between trials), and not before.
- **Values**: each value a trial is given must name a parameter and be of its kind (a
  number, a state, a stimulus of the right kind); anything else stops the run before
  the trial starts (`mxbiflow.statemachine.validate`).

### A stage written in Python

A stage is two classes. Its trial, a `MachineTrial`, keeps nothing from one trial to
the next: it gives the trial's machine, is given its values and gives back a record.
The `Stage` is what goes on from trial to trial: `next_trial()` gives each trial its
values and `decide(record)` reads each record and says whether the animal moves. The
scheduler that calls them is the framework's. The machine (`mxbiflow.statemachine.machine`) is written so that the
editor and the type checker see every reference: a name is an enum member, the trial's
parameters are the fields of a `TrialParams` model, and states, transitions and stimuli
are models that refer to them. A name is any string: a plain `str` works wherever an
enum member does. A model with more than one field takes keyword arguments only; an
action or an event of one field (`Show(Stim.TARGET)`) may go without.

```python
from enum import StrEnum, auto
from random import choice

from mxbiflow.scene.settlement import SettlementAction
from mxbiflow.statemachine.host import TrialRecord
from mxbiflow.statemachine.machine import (
    EXIT, Circle, Clear, Host, Machine, On, Outcome, ScreenTouch, Show, State, Time,
    Timeout, Touch, TrialParams,
)
from mxbiflow.statemachine.scene import MachineTrial, on_enter
from mxbiflow.statemachine.stage import Stage
from pydantic import BaseModel


class S(StrEnum):
    WAIT = auto()
    JUDGE = auto()
    FAST = auto()
    SLOW = auto()
    MISS = auto()


class Out(StrEnum):
    REWARD = auto()


class Stim(StrEnum):
    TARGET = auto()


class Verdict(StrEnum):
    FAST = auto()
    SLOW = auto()


class Params(TrialParams):
    reward_ms: Time = 500
    target_x: float = 0.5


class Extra(BaseModel):
    latency_ms: float


p = Params.refs()  # the parameters themselves, where a value could stand

MACHINE = Machine(
    params=Params,
    outputs=Out,
    stimuli=[
        Circle(
            name=Stim.TARGET, x=p.target_x, y=0.3, width=0.3, height=0.3, color="#ffffff"
        )
    ],
    states=[
        State(name=S.WAIT, timeout_ms=5000, on_entry=[Show(Stim.TARGET)]),
        State(name=S.JUDGE, on_entry=[Clear()]),
        State(
            name=S.FAST,
            timeout_ms=p.reward_ms,
            hold=[Out.REWARD],
            outcome=Outcome.correct,
        ),
        State(name=S.SLOW, timeout_ms=200, hold=[Out.REWARD], outcome=Outcome.correct),
        State(
            name=S.MISS, timeout_ms=2000, on_entry=[Clear()], outcome=Outcome.incorrect
        ),
    ],
    transitions=[
        On(source=S.WAIT, event=Touch(Stim.TARGET), target=S.JUDGE),
        On(source=S.WAIT, event=ScreenTouch(), target=S.MISS),
        On(source=S.WAIT, event=Timeout(), target=S.MISS),
        On(source=S.JUDGE, event=Host(Verdict.FAST), target=S.FAST),
        On(source=S.JUDGE, event=Host(Verdict.SLOW), target=S.SLOW),
        *(
            On(source=state, event=Timeout(), target=EXIT)
            for state in (S.FAST, S.SLOW, S.MISS)
        ),
    ],
)


class TouchingTrial(MachineTrial[Params]):
    def machine(self) -> Machine:
        return MACHINE

    @on_enter(S.JUDGE)  # Python where the data cannot say it
    def judge(self) -> None:
        self.note(Extra(latency_ms=self.now_ms))
        self.fire(Verdict.FAST if self.now_ms < 1500 else Verdict.SLOW)


class Touching(Stage[Params]):
    trial = TouchingTrial
    level_table = {"default": [1, 2]}
    correct = 0  # at the animal's level

    def next_trial(self) -> Params:  # the next trial's values
        if self.level == 1:
            return Params(reward_ms=500)
        return Params(reward_ms=choice((200, 300)), target_x=choice((0.3, 0.7)))

    def decide(self, record: TrialRecord) -> SettlementAction:  # up after 20 correct
        self.correct += record.outcome == Outcome.correct
        if self.correct < 20 or record.level == 2:
            return SettlementAction.NONE
        self.correct = 0
        return SettlementAction.LEVEL_UP


scene_manager.register([Touching.scene()])
```

- The machine is data: a state does its `on_entry` and `on_exit` instructions and has
  transitions tried in the order given; a group's transitions apply in its states, and
  its instructions run when the machine crosses its boundary. A transition may carry
  `actions`, and without a target it only runs them. An output is driven by
  `SetHigh(output=...)` and `SetLow(output=...)`, at once or `after_ms`; a pulse is
  `SetHigh(output=Out.REWARD)` with `SetLow(output=Out.REWARD, after_ms=p.reward_ms)`,
  and it outlasts the state unless `Cancel(Out.REWARD)` drops it.
- Two shortcuts are written out as those instructions, as cogforge's editor does:
  `timeout_ms` is a timer of the state's own (`<state>_time`), started on entry and
  stopped on exit, whose event is `Timeout()`; `hold` takes outputs high on entry and
  low on exit. `Machine.build` refuses a name that leads nowhere (a missing state, output,
  stimulus, timer) and an event with two transitions in one state, and says where.
- A parameter's type is its field's: `Time`, `Count`, `float` for any other number,
  `StateParam[S]` for where a transition leads and `StimulusParam[Stim]` for which
  stimulus to show or play; a field of another type is refused. Times carry their unit
  in the name (`timeout_ms`, `time_ms`, `after_ms`). `Params.refs().reward_ms` is the
  parameter itself: put it where a state or a stimulus takes a value. An event is a
  stimulus's, not a parameter's: for the touch of a stimulus a parameter names, give
  each stimulus it can name its own transition.
- `next_trial()` gives each trial its values as an instance of the parameters, so each
  is checked where it is written; the trial's `self.given` is that instance.
  `machine()` returns the same object while the machine does not change; it is built
  once, and again when a trial returns another (one made from a changed configuration).
- There is one stage object for each animal in a run: `self.animal`, `self.session`
  and `self.level` are the animal's, and what the stage keeps in memory (a count, a
  staircase) lasts the run. What must outlast the run belongs in the session's stage
  context. A trial reaches its stage as `self.stage`.
- A method marked `@on_enter(state)` runs when the state is entered, in the frame
  after: what it decides has one-frame resolution, and what must be exact belongs in
  the machine. It has `self.trial`, `self.now_ms`, `self.outcome`, `self.fire(name)` to
  send the machine `Host(name)`, and `self.note(model)` to keep a model's fields under
  `extra` in the trial's record.
- `decide(record)` is called for each trial that reached an outcome, before the trial
  is written: `record.outcome` is its outcome, `record.states` the states it went
  through and `record.extra` what its methods noted. What it returns moves the animal
  and is the record's `action`. By default the animal stays.

### An experiment file

The stages of a cogforge file run as they are, each trial with its parameters'
defaults:

```python
from mxbiflow.statemachine import load_experiment, machine_scenes

scene_manager.register(machine_scenes(load_experiment(Path("experiment.json"))))
```

To give trials their values and move animals between levels, write the file as Python
once and go on from there:

```
mxbiflow eject experiment.json my-experiment
```

writes `my-experiment/stages.py`, with each stage as one would write it by hand (its
enums, its parameters, its machine and its class), and the pictures and sounds as files
in `my-experiment/assets`. Register its `scenes`:

```python
from stages import scenes

scene_manager.register(scenes)
```

The machines built are the ones in the file (a test builds every example and
compares), except cogforge's node positions, which are left out. This goes one way:
`eject` never writes over an existing `stages.py`. The source is printed from a syntax
tree (`ast.unparse`) and formatted with ruff when ruff is installed.

### The editor

`mxbiflow editor`, run in the experiment's project, opens cogforge, the experiment
editor and board manager, in the browser. It runs cogforge's local service (the `cogforge`
package, which gives the browser the UI and reaches the boards; run alone with `uvx`, as
MATLAB users do) and, behind it in this environment, the trials of the
simulator, in the runner a rig uses (`mxbiflow.editor`). It listens on 127.0.0.1 only and
takes connections from the editor's own page only.

The stage flows of cogforge's prototype (graphs of nodes around a stage's trial,
cagelab/cogforge#39) are evaluated here too (`mxbiflow.flow`): before a simulated trial
the flow gives its values, after it whether the animal moves. The editor keeps each
animal's levels and what the flows remember, and sends them with each request.
`mxbiflow/flow/models.py` is generated from cogforge's `schema/flow.schema.json`, as
`models.py` is from the experiment schema.

A flow's own Python is a function of one of the project's modules, named in its
`pyproject.toml`:

```toml
[tool.mxbiflow]
flow-nodes = ["twoac.nodes"]
```

Every public function of such a module is a node the editor offers. Its annotated
parameters (`float`, `int`, `bool`, `str` or `FlowAction`) are the node's inputs, one with
a default optional; what it returns is its output, or a dataclass of them. The editor
reloads the modules when asked, so a changed file is seen without restarting
(`mxbiflow.flow.functions`). mxbiflow's own `pyproject.toml` names
`mxbiflow.flow.examples`, which the 2AC example calls.

```
uv run mxbiflow editor                                          # the UI of a cogforge release
uv run mxbiflow editor --ui ../cogforge/dist                    # cogforge built with `bun run build`
uv run mxbiflow editor --dev http://localhost:5180 --port 5190  # with cogforge's `bun run dev`
```

The UI comes with a release of the `cogforge` package: its tag adds the built UI on a
commit beside cogforge's main. Until mxbiflow pins a release (it pins a commit of main for
now), `--ui` or `--dev` is needed.

## Experiment manifest and stage configurations

`--describe` (`uv run main.py --describe`) prints the experiment's manifest as
JSON and exits without a window, hardware or run. Deploying writes it to the
experiment's entry, and cogmote reads it for the settings forms, stage and level
choices, titles and the stage editor. It holds `manifest_version`,
`framework: mxbiflow`, the name and version from `pyproject.toml`, the settings
with their JSON Schemas (`hardware` with scope `device`, `session` with scope
`run`), and the stages in registration order with their title, description, levels, stage
configuration schema and `config.json` template.

## What an experiment gets by default

An experiment written with mxbiflow declares nothing to be deployed and started
(cagelab/cogmote ADR 0005). Its framework gives the defaults:

| | Command |
| --- | --- |
| install | `uv sync --locked` |
| describe | `uv run --locked main.py --describe` |
| run | `uv run main.py --from-cogmote` |

To change one, put a `cogmote.yaml` in the repository's root. It overrides what it
names, as an argument list that doesn't go through a shell:

```yaml
run: [uv, run, --locked, main.py, --from-cogmote]
```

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
`levels: dict[LevelID, LevelT]`, marked `x-mxbi-levels` in the schema.
`config.json` maps `"default"` to the stage configuration and animal names to
overrides, only the fields that differ, merged over the default before
validation: `for_animal(TouchConfig, TouchscreenTraining.config_document(), name)`.
A stage without levels may use any pydantic model as `config_model`.
`config_document()` returns the document cogmote sent for the stage with the
run's configuration (`stages` in the experiment configuration), else the
template.

## CogMatrix sessions

Every run is recorded in CogMatrix by the rig itself, with the CogMatrix token
cogmoteGO serves on loopback (`mxbiflow.infra.cogmatrix_sync`). When the game
loop starts, mxbiflow creates the session with `create_from_device`, using:

- every subject of the cogmote experiment config;
- the protocol picked in cogmote and the experiment repository's git version
  as its implementation;
- the operator from the config.

When the game loop quits, mxbiflow ends the session and uploads the results to
the storage repository picked in cogmote: by default each `DataLogger`'s file,
with whatever name and type it has, and the session snapshot, then any camera
recordings. To add a file, such as one the experiment writes itself, name it:

```python
flow = get_mxbiflow()
stage_dir = flow.session.absolute_animal_data_path(animal) / stage
flow.upload_file(stage_dir / "fit.csv")
```

The file has to be under the run's data directory, and uploads under the name
`<animal>-<stage>-<file>`. Two files with the same name in a run are an error at
that call, and so is a path outside the data directory. A file named but gone at
upload time logs a warning and the others still upload. There is no setting to
turn uploads off and no pattern matching: an experiment names what it wants.

Every step is kept under `.mxbiflow/state/cogmatrix/` until CogMatrix
has it, so a run that started offline or whose uploads failed is completed in
the background of the next run. Without an experiment config in cogmote the run
is not recorded.

The rig's device must exist in CogMatrix before its runs are recorded: an
administrator creates it with the rig's cogmote code, and CogMatrix links each
session to the device of the token that created it. Until then every run fails
with `UnregisteredDeviceError`; mxbiflow logs the code to create and keeps the
run's record, so the next start records it once the device exists.

## Camera recording

With **Record the camera** on in the device's cogmote configuration
(`recording.record_camera`), the rig records its own camera during the game
loop (`mxbiflow.infra.camera_recording`). MediaMTX serves the camera on path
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
A cue's time is the trial time minus the capture of the file's first frame: its
start minus `recording.capture_latency_ms`, the delay from the camera to MediaMTX,
measured once by filming a millisecond clock.

The exports wait in the run's record under `.mxbiflow/state/cogmatrix/`, on top of
the segments until the upload ends, so a session needs about twice its recording in
free disk space. A failed export, for lack of disk or because the playback server is
off, shows in the run end steps and keeps the segments; the next start retries it.

## Run end

When the game loop quits, `run_experiment` finishes the run without a confirm
step (cagelab/cogmote#424):

- the run summary (per animal: trials, accuracy, duration, stage levels) goes to
  cogmoteGO's `run-summary` broadcast;
- the steps after the run (end the CogMatrix session, upload the results,
  export and upload the camera recording, send the report) go to the device status as
  `steps`, with `state: finishing`, then `failed` when a step failed, else
  `idle`. Failed CogMatrix steps are retried at the next start; a failed
  report is not;
- the rig screen shows both until the steps are done, then 15 seconds longer.

The report is sent when the session config's `send_email` asks for it,
however the run ended (cogmote's Stop, `q` on the rig, or SIGTERM). The next
run clears the steps and the summary. A crash marks the status `failed`
with a failed `run` step.

## Reports

Crash reports (`mxbiflow.infra.send_crash_report`) and "run not started"
notices are plain-text notifications sent through cogmoteGO's
`POST /notifications`, cut to the 10 KB limit.

The daily session report is a structured report sent with pymoteGO's
`Client.report` through cogmoteGO's `POST /reports`: its title, the session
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
and read at runtime through `get_mxbiflow().mxbi.eyetracker`, which is `None`
when no eyetracker is configured. mxbiflow itself has only the `mock` tracker;
real trackers come from plugin packages, which add their configuration `type`
through the `mxbiflow.eyetrackers` entry point group (see
[docs/eyetracking.md](docs/eyetracking.md#plugins)). The mx-eye tracker is the
private `mxbiflow-mx-eye` package: an experiment that uses it depends on that
package, and a hardware configuration naming a `type` no installed plugin
provides fails to load.

Scenes consume gaze once per frame through `get_mxbiflow().eye_sample`, which
is `None` when no usable sample is available. See
[docs/eyetracking.md](docs/eyetracking.md) for the data flow, the `None`
semantics and a per-frame example.

The former `pymxbi` package is now part of mxbiflow. Replace imports such as
`pymxbi.detector` with `mxbiflow.driver.detector`; no compatibility namespace
is installed.

## Requirements

- Python 3.14+
- pygame-ce and PySide6
