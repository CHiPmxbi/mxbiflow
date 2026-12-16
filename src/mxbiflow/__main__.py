import json
from pathlib import Path

from cyclopts import App, Parameter

from . import init_gameloop, set_base_path
from .cogsoma import Camera, Cogmote, load_config, print_manifest, report_failures
from .cogsoma.dto.remote import RemoteConfiguration
from .cogsoma.start import NO_FLAGS, RunFlags
from .scene import SceneManager
from .ui.run_end_screen import show_summary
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
    """Print the JSON Schema of a run's configuration file."""
    print(json.dumps(RemoteConfiguration.model_json_schema(), indent=2))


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
    config.save_locally(game.session)
    cogmote = camera = None
    if config.remote is not None:
        cogmote = Cogmote(game, config.remote.cogmote)
        camera = Camera(game, config.remote.camera)

    game.play()

    config.save_locally(game.session)
    if cogmote is None:
        show_summary(game)
    else:
        assert camera is not None
        video = camera.stop()
        cogmote.finish(
            [cogmote.write_back(), camera.export(video), cogmote.send_report()]
        )


def main(argv: list[str] | None = None) -> None:
    app(argv)


if __name__ == "__main__":
    main()
