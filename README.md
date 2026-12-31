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

Use Python 3.14 or newer and uv. Platform SDKs are optional dependencies of individual experiments.

```shell
uv sync --locked
uv run python -c "import mxbiflow"
```

## A small experiment

A stage is a `Scene`, and mxbiflow creates a new one for every trial. In this one the
animal touches the screen and gets a reward. Save it as `main.py`:

```python
from pathlib import Path

from pygame import MOUSEBUTTONDOWN, Event, Surface

from mxbiflow import Scene, SceneManager, set_base_path
from mxbiflow import Experiment
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_run_config_path
from mxbiflow.ui.wizard import run_wizard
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


def main() -> None:
    set_base_path(Path.cwd())
    setup_logging()
    scenes = SceneManager()
    scenes.register([Touch])

    path = get_run_config_path()
    if run_wizard(scenes):
        config = Configuration.read(path)
        with Experiment(scenes, config.session) as experiment:
            result = experiment.run()
        config.with_subjects(experiment.session.subjects()).write(path)
        print(result.path)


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

## Local setup

Use `run_wizard(scene_manager)` for local setup. Experiments may supply a `PanelSource` to the individual panels and offer an optional subject picker before launch. Personal sign-in belongs to the picker. Keep credentials out of configuration and use device credentials separately for optional research recording. Manual setup and file-based launches require no operator login.
