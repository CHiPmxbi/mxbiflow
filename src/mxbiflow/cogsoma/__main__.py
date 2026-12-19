import json
import logging
from pathlib import Path

from cyclopts import App, Parameter

from .. import init_gameloop, set_base_path
from ..core.configuration import Configuration
from ..infra.progress import Progress
from ..scene import SceneManager
from ..ui.run_end_window import show_summary
from ..utils.logger import setup_logging
from . import (
    Camera,
    Cogmote,
    CrashReports,
    RemoteSessionConfig,
    load_config,
    print_manifest,
    report_failures,
)
from .cogmatrix.upload_command import list_runs, upload_run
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
    print(json.dumps(RemoteSessionConfig.model_json_schema(), indent=2))


@app.command
def upload(run: str | None = None, /) -> None:
    """Upload a run whose upload to CogMatrix failed, or list those runs.

    Run it on the rig, in the experiment's directory.
    """
    set_base_path(Path.cwd())
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # It logs the URL of every request, also the signed ones of the storage.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if run is None:
        list_runs()
    else:
        upload_run(run)


@app.default
@app.command
def run(flags: RunFlags = NO_FLAGS) -> None:
    """Run mxbiflow without an experiment, with the idle stage only (the default)."""
    set_base_path(Path.cwd())
    setup_logging()
    report_failures(lambda: _run(flags))()


def _run(flags: RunFlags) -> None:
    scenes = SceneManager()
    if flags.manifest:
        print_manifest(scenes)
        return
    match load_config(scenes, flags.config):
        case Configuration() as config:
            _run_local(scenes, config)
        case RemoteSessionConfig() as config:
            _run_remote(scenes, config)
        case None:  # the panels were closed
            return


def _run_local(scenes: SceneManager, config: Configuration) -> None:
    game = init_gameloop(scenes, config.session, config.hardware)
    with game, CrashReports(game):
        game.play()
    show_summary(game)


def _run_remote(scenes: SceneManager, config: RemoteSessionConfig) -> None:
    experiment_config = config.experiment_config
    cogsoma_config = config.cogsoma_config
    game = init_gameloop(scenes, experiment_config.session, experiment_config.hardware)
    progress = Progress()
    with (
        game,
        Cogmote(game, cogsoma_config.cogmote, progress) as cogmote,
        Camera(game, cogsoma_config.camera, progress) as camera,
    ):
        cogmote.started()
        game.play(
            trial_publisher=cogmote.trial_publisher,
            remote_control=cogmote.remote_control,
        )
        cogmote.finishing()
        video = camera.stop()
        cogmote.finish()
        camera.export(video)


def main(argv: list[str] | None = None) -> None:
    app(argv)


if __name__ == "__main__":
    main()
