import json
import sys
from pathlib import Path

from cyclopts import App, Parameter

from . import set_base_path
from .bootstrap import Experiment
from .core.configuration import Configuration
from .core.path import get_run_config_path
from .errors import RunRefused
from .models.session_config import SessionConfig
from .scene import SceneManager
from .ui.wizard import run_wizard
from .utils.logger import logger, setup_logging

app = App(
    name="mxbiflow",
    help="Run mxbiflow on this machine alone, or print the configuration's schema.",
    version_flags=[],
    default_parameter=Parameter(negative=()),
    result_action="return_value",
)


@app.command
def schema() -> None:
    """Print the JSON Schema of a run's configuration file."""
    print(json.dumps(SessionConfig.model_json_schema(), indent=2))


@app.default
@app.command
def run(*, config: Path | None = None) -> None:
    """Run mxbiflow without an experiment, with the idle stage only (the default).

    Parameters
    ----------
    config
        Take the configuration from this file, without the panels.
    """
    set_base_path(Path.cwd())
    setup_logging()
    try:
        _run(config)
    except RunRefused as error:
        logger.error("run not started: %s", error)
        sys.exit(1)


def _run(config_file: Path | None) -> None:
    scenes = SceneManager()
    if config_file is None:
        if not run_wizard(scenes):  # the panels were closed
            return
        config_file = get_run_config_path()

    configuration = Configuration.read(config_file)
    with Experiment(scenes, configuration.session, experiment="Idle") as experiment:
        experiment.run()
    configuration.with_subjects(experiment.session.subjects()).write(config_file)


def main(argv: list[str] | None = None) -> None:
    app(argv)


if __name__ == "__main__":
    main()
