import json
import logging
from pathlib import Path

from cyclopts import App, Parameter

from .. import init_gameloop, set_base_path
from ..scene import SceneManager
from ..ui.run_end_screen import show_summary
from ..utils.logger import setup_logging
from . import Camera, Cogmote, load_config, print_manifest, report_failures
from .cogmatrix.upload_command import list_runs, upload_run
from .dto.remote import RemoteSessionConfig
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
    config = load_config(scenes, flags.config)
    if config is None:
        return
    game = init_gameloop(scenes, config.session, config.hardware)
    cogmote = camera = None
    if config.remote is not None:
        cogmote = Cogmote(game, config.remote.cogmote)
        camera = Camera(game, config.remote.camera)

    game.play()

    if cogmote is None:
        show_summary(game)
    else:
        assert camera is not None
        video = camera.stop()
        cogmote.finish()
        camera.export(video)


def main(argv: list[str] | None = None) -> None:
    app(argv)


if __name__ == "__main__":
    main()
