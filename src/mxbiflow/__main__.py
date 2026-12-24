import json
import sys
from pathlib import Path

from cyclopts import App, Parameter

from . import init_gameloop, set_base_path
from .core.configuration import Configuration
from .core.hardware import hardware_lock
from .core.path import get_run_config_path
from .errors import RunRefused
from .models.session_config import SessionConfig
from .scene import SceneManager
from .ui.run_end_window import show_summary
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
    with hardware_lock():
        config = Configuration.read(config_file)
        if config.session.record_cogmatrix:
            raise RunRefused("record_cogmatrix requires a fresh managed grant")
        if config.session.send_report or config.session.record_video:
            raise RunRefused(
                "use python -m mxbiflow.cogsoma --config for video or reporting"
            )
        game = init_gameloop(scenes, config.session, config.hardware)
        with game:
            game.play()
    show_summary(game)


def main(argv: list[str] | None = None) -> None:
    app(argv)


if __name__ == "__main__":
    main()
