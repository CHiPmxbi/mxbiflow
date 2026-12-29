import json
import logging
from pathlib import Path

from cyclopts import App, Parameter

from .. import set_base_path
from ..models.session_config import SessionConfig
from ..scene import SceneManager
from ..utils.logger import setup_logging
from . import (
    report_failures,
)
from .cogmatrix.upload_command import list_runs, upload_run
from .launch import run_experiment
from .start import NO_FLAGS, RunFlags

app = App(
    name="python -m mxbiflow.cogsoma",
    help="Run with cogmote, upload a run again, or print the configuration's schema.",
    version_flags=[],
    default_parameter=Parameter(negative=()),
    result_action="return_value",
)


@app.command
def schema() -> None:
    """Print the JSON Schema of the configuration cogmote sends."""
    print(json.dumps(SessionConfig.model_json_schema(), indent=2))


@app.command
def upload(run: str | None = None, /, *files: Path) -> None:
    """Retry a saved run and optionally append paths relative to its data root.

    Run it on the rig, in the experiment's directory.
    """
    set_base_path(Path.cwd())
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # It logs the URL of every request, also the signed ones of the storage.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if run is None:
        list_runs()
    else:
        upload_run(run, files)


@app.default
@app.command
def run(flags: RunFlags = NO_FLAGS) -> None:
    """Run mxbiflow without an experiment, with the idle stage only (the default)."""
    set_base_path(Path.cwd())
    setup_logging()
    report_failures(lambda: _run(flags))()


def _run(flags: RunFlags) -> None:
    scenes = SceneManager()
    run_experiment(scenes, flags, experiment="Idle")


def main(argv: list[str] | None = None) -> None:
    app(argv)


if __name__ == "__main__":
    main()
