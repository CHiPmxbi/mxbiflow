"""The shared entry point for registered scenes and the idle CLI."""

from contextlib import ExitStack, nullcontext
from pathlib import Path

from .. import init_gameloop
from ..core.configuration import Configuration
from ..core.hardware import hardware_lock, read_hardware
from ..errors import RunRefused
from ..infra.progress import Progress
from ..scene import SceneManager
from ..ui.run_end_window import show_summary
from .camera.service import Camera
from .cogmatrix.service import CogMatrix
from .cogmote.service import Cogmote
from .failures import ManagedStartup, managed_launch
from .start import RunFlags, load_config


def run_experiment(scenes: SceneManager, flags: RunFlags, *, experiment: str) -> None:
    """Keep the shared hardware lock from the authoritative read through finalization."""
    with ManagedStartup() if managed_launch() else nullcontext() as startup:
        config = load_config(scenes, flags.config)
        if config is None:
            return
        with hardware_lock():
            hardware, _ = read_hardware()
            if config.hardware != hardware:
                raise RunRefused(
                    "hardware changed before startup, review the new configuration"
                )
            _play(scenes, config, flags.config, experiment=experiment, startup=startup)


def _play(
    scenes: SceneManager,
    config: Configuration,
    config_path: Path | None,
    *,
    startup: ManagedStartup | None,
    experiment: str,
) -> None:
    """Run under the caller's shared hardware lock through finalization."""
    session = config.session
    hardware = config.hardware
    game = init_gameloop(
        scenes, session, hardware, experiment=experiment, config_path=config_path
    )
    progress = Progress()
    with game, ExitStack() as stack:
        controller = stack.enter_context(Cogmote(game, progress))
        camera = (
            stack.enter_context(Camera(game, hardware.camera, progress))
            if session.record_video
            else None
        )
        matrix = (
            stack.enter_context(
                CogMatrix(
                    game.session,
                    session.cogmatrix,
                    progress,
                    title=f"session {game.session.session_id}",
                )
            )
            if session.cogmatrix.enabled
            else None
        )
        controller.started()
        if startup is not None:
            startup.ready()
        game.play(
            trial_publisher=controller.trial_publisher,
            remote_control=controller.remote_control,
        )
        if matrix:
            matrix.end()
        controller.finishing()
        video = camera.stop_after_play() if camera else None
        if matrix:
            files = [game.session.snapshot_path]
            files.extend(
                game.session.animal_data_path(subject.name)
                for subject in session.subjects
            )
            matrix.finish(files, video)
        elif camera:
            camera.export(video)
        controller.finish()
    if startup is None:
        show_summary(game)
