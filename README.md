# mxbiflow

English | [简体中文](README.zh-CN.md)

<!-- --8<-- [start:introduction] -->

mxbiflow is a framework for experiments on in-cage training devices such as MXBI and
cagelab-2.

In the cage, several animals share one device, and each has its own course of training.
mxbiflow tracks each animal's progress and advances its training automatically.

You write the stages. mxbiflow does the rest of a run: the configuration panels, the
window and the hardware (rewarders, RFID and beam detectors, eye trackers), which animal
plays which stage, and the data files.

## Installation

This local DEV branch requires Python 3.14 or later and uv. Keep the three SDK
worktrees alongside mxbiflow in this layout. The workspace root can be anywhere.

```text
cogsoma-ws/
  mxbi-ws/mxbiflow-auth-redesign/
  cogmote-ws/cogmote-auth-redesign/sdk/python/
  cogmote-ws/pymoteGO-auth-redesign/
  cogmatrix-ws/cogmatrix-python-auth-redesign/packages/sdk/
```

From `mxbi-ws/mxbiflow-auth-redesign`, sync and verify the imports.

```shell
uv sync --locked
uv run python -c "import cogmatrix, cogmote, pymotego, mxbiflow"
```

The paths in `[tool.uv.sources]` are relative to `pyproject.toml`. All three SDKs
are editable, so source edits take effect on the next run. The lockfile fixes
registry dependencies but does not freeze the contents of local worktrees.
Before release, replace the local sources with published SDK versions, regenerate
`uv.lock` and verify installation without the sibling worktrees.

## A small experiment

A stage is a `Scene`, and mxbiflow creates a new one for every trial. In this one the
animal touches the screen and gets a reward. Save it as `main.py`:

```python
from pathlib import Path

from pygame import MOUSEBUTTONDOWN, Event, Surface

from mxbiflow import Scene, SceneManager, set_base_path
from mxbiflow.cogsoma import parse_flags, report_failures, run_experiment
from mxbiflow.utils.logger import setup_logging


class Touch(Scene):
    def start(self) -> None:
        self._running = True

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None:
        if event.type == MOUSEBUTTONDOWN:
            self._mxbiflow.mxbi.rewarder.give_reward(500)
            self._running = False  # ends the trial

    def update(self, dt_s: float) -> None: ...

    def draw(self, screen: Surface) -> None:
        screen.fill("darkgreen")


@report_failures
def main() -> None:
    set_base_path(Path.cwd())
    setup_logging()
    scenes = SceneManager()
    scenes.register([Touch])

    run_experiment(scenes, parse_flags())


if __name__ == "__main__":
    main()
```

```shell
uv run main.py
```

The panels ask for the hardware, with mock devices for a machine without any, and for the
animals. They choose from the animals in `~/.config/mxbi/db.json`, so write that file
first:

```json
{ "experimenter": ["me"], "animals": { "0001": "Mira" } }
```

With the mock detector, `0` brings the first animal to the device, `l` takes it away and
`q` ends the run.

<!-- --8<-- [end:introduction] -->

## Running from cogmote

Use the same entry for local `--config` and a single-use `--request` from cogmoteGO. Hardware lives in `~/.config/mxbi/hardware.json`. Video, reports and CogMatrix recording default to off. See [Writing main](docs/en/main.md).

## Documentation

The pages below, with the API reference, are at <https://mxbiflow-docs.cogsoma.org>.
`uv run --only-group docs python scripts/build_docs.py` builds the site into `site/`.

Writing an experiment:

- [Writing a stage](docs/en/stages.md): configuration, levels and reporting a trial
- [Writing `main`](docs/en/main.md): where the configuration comes from, the services, the run end
- [Eye tracking](docs/en/eyetracking.md)
- [Logging](docs/en/logging.md)

Running it:

- [Local run](docs/en/local-run.md): the files on the rig
- [Configuration](docs/en/configuration.md): the session, the subjects and the hardware
- [Keyboard shortcuts](docs/en/shortcuts.md)

With cogmote and CogMatrix:

- [Deploying](docs/en/deploy.md): entry points and the systemd service
- [Remote control](docs/en/remote-control.md): the commands, and adding your own
- [CogMatrix sessions](docs/en/cogmatrix.md): what uploads, failed uploads, camera recording
- [Data exchanged with cogmote](docs/en/cogmote.md)
