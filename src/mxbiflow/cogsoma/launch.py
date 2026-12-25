"""The shared entry point for registered scenes and the idle CLI."""

from contextlib import ExitStack, nullcontext

from .. import init_gameloop
from ..core.configuration import Configuration
from ..core.hardware import hardware_lock, read_hardware
from ..driver import MXBIModel
from ..errors import RunRefused
from ..infra.progress import Progress
from ..scene import SceneManager
from ..ui.run_end_window import show_summary
from .camera.service import Camera
from .cogmatrix.service import CogMatrix
from .cogmote.service import SEND_REPORT, Cogmote, send_report
from .dto.remote import RemoteSessionConfig
from .failures import ManagedStartup
from .start import RunFlags, load_config


def run_experiment(scenes: SceneManager, flags: RunFlags) -> None:
    """Keep the shared hardware lock from the authoritative read through finalization."""
    with ManagedStartup() if flags.request is not None else nullcontext() as startup:
        config = load_config(scenes, flags.config, request=flags.request)
        if config is None:
            return
        with hardware_lock():
            hardware, _ = read_hardware()
            if isinstance(config, Configuration):
                if config.hardware != hardware:
                    raise RunRefused(
                        "hardware changed before startup, review the new configuration"
                    )
                request = RemoteSessionConfig(configuration=config.session)
            else:
                request = config
            _play(scenes, request, hardware, startup=startup)


def _play(
    scenes: SceneManager,
    request: RemoteSessionConfig,
    hardware: MXBIModel,
    *,
    startup: ManagedStartup | None,
) -> None:
    """Run under the caller's shared hardware lock through finalization."""
    session = request.configuration
    context = request.context
    if session.record_cogmatrix and context.cogmatrix is None:
        raise RunRefused(
            "record_cogmatrix requires context.cogmatrix.experimentGrantId"
        )
    game = init_gameloop(scenes, session, hardware)
    progress = Progress()
    with game, ExitStack() as stack:
        controller = (
            stack.enter_context(Cogmote(game, context.cogmote, progress))
            if startup is not None
            else None
        )
        camera = (
            stack.enter_context(Camera(game, hardware.camera, progress))
            if session.record_video
            else None
        )
        matrix = (
            stack.enter_context(
                CogMatrix(
                    game.session,
                    context.cogmatrix,
                    progress,
                    title=f"{context.cogmote.device_name if context.cogmote else 'local'} session {game.session.session_id}",
                )
            )
            if session.record_cogmatrix
            else None
        )
        if controller and startup is not None:
            controller.started()
            startup.ready()
            game.play(
                trial_publisher=controller.trial_publisher,
                remote_control=controller.remote_control,
            )
            controller.finishing()
        else:
            game.play()
        video = camera.stop() if camera else None
        if controller:
            controller.finish()
        elif session.send_report:
            with progress.step(SEND_REPORT):
                progress.done(SEND_REPORT, url=send_report(game, "local"))
        if matrix:
            files = [game.session.snapshot_path]
            files.extend(
                game.session.animal_data_path(subject.name)
                for subject in session.subjects
            )
            matrix.finish(files, video)
        elif camera:
            camera.export(video)
    if startup is None:
        show_summary(game)
