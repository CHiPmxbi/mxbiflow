import json
from collections.abc import Sequence
from pathlib import Path

from cyclopts import App, Parameter

from . import set_base_path
from .editor import ServeError
from .editor import serve as serve_editor
from .models.experiment import experiment_config_schema
from .run import RunFlags, run_experiment
from .scene import SceneManager
from .scene.idle.idle import IDLE
from .statemachine import load_experiment
from .statemachine.eject import eject as write_python
from .utils.logger import setup_logging

app = App(
    name="mxbiflow",
    help="Run an experiment, or print the schema of its configuration.",
    version_flags=[],
    default_parameter=Parameter(negative=()),
    result_action="return_value",
)


@app.command
def schema() -> None:
    """Print the JSON Schema of the cogmote experiment configuration."""
    print(json.dumps(experiment_config_schema(), indent=2))


@app.command
def eject(experiment: Path, directory: Path = Path(".")) -> None:
    """Write a cogforge experiment file as Python (stages.py and its assets).

    Parameters
    ----------
    experiment
        The experiment JSON file written by cogforge.
    directory
        Where to write; an existing stages.py is never written over.
    """
    print(write_python(load_experiment(experiment), directory, experiment.name))


@app.command
def editor(
    *,
    ui: Path | None = None,
    dev: str | None = None,
    port: int = 0,
    no_browser: bool = False,
) -> None:
    """Open cogforge, the experiment editor, on this project in the browser.

    Run it in the experiment's project (``uv run mxbiflow editor``): what the editor runs
    in Python, it runs in this environment. Stop it with Ctrl-C.

    Parameters
    ----------
    ui
        A folder with cogforge's built UI (``bun run build`` makes ``dist``), instead
        of the one a release of cogforge carries.
    dev
        The URL of cogforge's development server (``bun run dev``) instead, which
        passes ``/ws`` on to this port.
    port
        The port to listen on, at 127.0.0.1; 0 takes a free one.
    no_browser
        Only print the editor's address.
    """
    try:
        serve_editor(ui=ui, dev=dev, port=port, browser=not no_browser)
    except ServeError as error:
        raise SystemExit(f"mxbiflow editor: {error}") from error


@app.default
@app.command
def run(flags: RunFlags = RunFlags()) -> None:
    """Run the experiment (the default)."""
    set_base_path(Path.cwd())
    setup_logging()

    scene_manager = SceneManager()
    scene_manager.register([IDLE])
    run_experiment(scene_manager, argv=flags.argv())


def main(argv: Sequence[str] | None = None) -> None:
    app(argv)


if __name__ == "__main__":
    main()
