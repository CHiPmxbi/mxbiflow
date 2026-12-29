import signal
from contextlib import ExitStack
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self

import pygame
from pygame import Event

from mxbiflow.driver import MXBI

from ..commands import CommandRegistry
from ..core.configuration import Configuration
from ..core.context import MXBIFlow, TrialPublisher
from ..core.path import get_run_config_path
from ..errors import DeviceFailed, RunRefused
from ..models.session import Session
from ..scene import SceneManager
from ..scene.idle.idle import IDLE
from ..utils.logger import logger
from .builtin_commands import builtin_commands
from .controls import Controls
from .detector_bridge import DetectorBridge
from .failure_screen import FailureScreen
from .scheduler import Scheduler
from .shortcuts import handle_key


class RemoteControl(Protocol):
    """Runs the commands that arrive from outside the rig, once per frame."""

    def poll(self) -> None: ...


class Game:
    """One run: ``with game:`` opens the rig and starts the session, ``play`` runs it.

    Creating a ``Game`` only puts its parts together. The rig closes and the session ends
    as soon as ``play`` returns, or when the ``with`` block ends before that.

    After an error in ``play``, or later in the ``with`` block, the animals see the
    session's ``fault_fallback`` scene or a black screen, not the desktop: the block then
    ends only when a person stops the run. The services in the block report the error
    before that.
    """

    def __init__(
        self,
        configuration: Configuration,
        session: Session,
        scene_manager: SceneManager,
        detector_bridge: DetectorBridge,
        mxbi: MXBI,
        *,
        config_path: Path | None = None,
    ) -> None:
        self._config_path = config_path
        self._configuration = configuration
        self._scene_manager = scene_manager
        if session.config.default_scene:
            self._scene_manager.default_scene = session.config.default_scene
        if session.config.fault_fallback:
            self._scene_manager.fault_fallback = session.config.fault_fallback

        self._session = session
        self._mxbi = mxbi
        self._aplayer = self._mxbi.aplayer
        self._detector_bridge = detector_bridge

        self._mxbiflow = MXBIFlow(self._session, self._mxbi)
        self._scheduler = Scheduler(self._mxbiflow, self._scene_manager)

        self._controls = Controls(self._mxbiflow, self._scheduler, self._scene_manager)
        stages = [name for name in scene_manager.scenes if name != IDLE.name()]
        self._commands = CommandRegistry(builtin_commands(self._controls, stages))

        self._clock = pygame.time.Clock()
        self._open = False
        self._played = False
        self._accepted = False
        self._failure_screen = FailureScreen(self._mxbiflow, self._open_window)

    def __enter__(self) -> Self:
        """Open the window and the hardware, then start the session.

        Raises ``RunRefused`` when the hardware does not open or the session cannot start.
        """
        self._open = True
        try:
            self._screen = self._open_window()
            self._detector_bridge.register()
            self._open_hardware()
            self._start_first_scene()
            # Last: hardware that does not open takes no session number.
            self._session.start()
        except BaseException:
            self._close_after_error()
            raise
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Close what is still open, after a failed run only once a person stopped it."""
        if error is None:
            self._close()
            return
        try:
            # Ctrl+C is no Exception: a person ended the run.
            if self._played and isinstance(error, Exception):
                self._wait_after_failure()
        finally:
            self._close_after_error()

    def _wait_after_failure(self) -> None:
        if not self._failure_screen.shown:
            # It failed after ``play``: the hardware a scene may use is closed.
            self._failure_screen.show()
        self._failure_screen.wait_until_stopped()

    def _open_window(self) -> pygame.Surface:
        if not pygame.display.get_init():
            pygame.display.init()
        size = self._mxbi.screen_size
        flags = pygame.FULLSCREEN if self._session.config.fullscreen else 0
        screen = pygame.display.set_mode((size.width, size.height), flags)
        if self._session.config.hide_cursor:
            pygame.mouse.set_visible(False)
        return screen

    def _open_hardware(self) -> None:
        try:
            self._mxbi.begin()
            self._aplayer.open(enabled=self._session.config.enable_audio)
        except Exception as error:
            logger.exception("the hardware does not open")
            raise RunRefused(f"the hardware does not open: {error}") from error

    def _start_first_scene(self) -> None:
        scene = self._scene_manager.default_scene
        self._scene_manager.switch(scene(self._mxbiflow), defer=False)
        self._session.set_current_scene(scene.name())

    @property
    def mxbiflow(self) -> MXBIFlow:
        """The run's state: its session, trials and hardware."""
        return self._mxbiflow

    @property
    def session(self) -> Session:
        return self._session

    @property
    def controls(self) -> Controls:
        """What the rig's operator can do to the run, such as ending it."""
        return self._controls

    @property
    def commands(self) -> CommandRegistry:
        """mxbiflow's commands, for a ``RemoteControl``; an experiment registers its
        own here, before ``play``."""
        return self._commands

    def accept(self) -> None:
        """Commit only after hardware and required services are ready."""
        if not self._open:
            raise RuntimeError("open the game before acceptance")
        if not self._accepted:
            if self._config_path is None:
                self._save_configuration()
            self._accepted = True

    def play(
        self,
        *,
        trial_publisher: TrialPublisher | None = None,
        remote_control: RemoteControl | None = None,
    ) -> None:
        """Run the experiment until it quits.

        ``trial_publisher`` gets every trial, and ``remote_control`` is polled once per
        frame; whoever created them closes them. Without them the run stays on the rig.

        SIGTERM quits it like the quit command.

        On normal completion save progress to the input file. A wizard run
        also saves its initial selection on acceptance.

        Raises ``DeviceFailed`` in the frame after a rewarder or detector failed.
        """
        if not self._open:
            raise RuntimeError("open the game first: with game: game.play()")
        self._played = True
        signal.signal(signal.SIGTERM, lambda *_: self._terminate())
        self._mxbiflow.trial_publisher = trial_publisher
        try:
            self.accept()
            while not self._controls.quit_requested:
                self._run_frame(remote_control)
            # The trial that is still running is saved here.
            if self._scene_manager.current is not None:
                self._scene_manager.current.quit()
        except Exception as error:
            self._end_after_failure(error)
            raise
        except BaseException:
            self._close_after_error()
            raise
        self._close()
        self._save_configuration()

    def _terminate(self) -> None:
        self._failure_screen.stop()
        self._controls.quit()

    def _run_frame(self, remote_control: RemoteControl | None) -> None:
        dt = self._clock.tick(self._session.config.max_fps) / 1000.0

        self._mxbi.check()
        self._detector_bridge.emit_pygame_event()
        if remote_control is not None:
            remote_control.poll()

        for event in pygame.event.get():
            self._handle_event(event)
            self._scheduler.handle_event(event)
            self._scene_manager.handle_event(event)

        self._scene_manager.update(dt)
        self._aplayer.update()
        self._scheduler.update()
        self._mxbiflow.update()

        self._screen.fill((0, 0, 0))

        self._scene_manager.draw(self._screen)
        if (
            self._scene_manager.apply_pending()
            and self._scene_manager.current is not None
        ):
            self._session.set_current_scene(type(self._scene_manager.current).name())

        pygame.display.flip()

    def _end_after_failure(self, error: Exception) -> None:
        """End the session and show the failure, with the hardware still open.

        Only a failed device leaves the stage sound: then its trial is saved too.
        """
        self._aplayer.cancel_all()
        try:
            if isinstance(error, DeviceFailed):
                self._scheduler.end_trial()
        except Exception:  # noqa: BLE001 - never mask the error that ended the run
            logger.exception("cannot end the trial after a failure")
        self._mxbiflow.timer.cancel_all()
        try:
            self._session.end()
        except Exception:  # noqa: BLE001 - never mask the error that ended the run
            logger.exception("cannot end the session after a failure")
        self._failure_screen.show(self._scene_manager.fault_fallback)

    def _save_configuration(self) -> None:
        self._configuration.with_subjects(self._session.subjects()).write(
            self._config_path or get_run_config_path()
        )

    def _handle_event(self, event: Event) -> None:
        match event.type:
            case pygame.QUIT:
                self._controls.quit()
            case pygame.KEYDOWN:
                handle_key(event.key, self._controls, self._detector_bridge)
            case _:
                pass

    def _close(self) -> None:
        """End the session and close the rig; does nothing when it is closed."""
        if not self._open:
            return
        self._open = False
        # Runs from the last line to the first, all of them even when one fails.
        with ExitStack() as closing:
            closing.callback(pygame.display.quit)
            closing.callback(self._mxbi.quit)
            if self._session.start_at is not None:
                closing.callback(self._session.end)

    def _close_after_error(self) -> None:
        """Close, and only log what fails: the error that ended the run counts."""
        try:
            self._close()
        except Exception:  # noqa: BLE001 - never mask the error that ended the run
            logger.exception("cannot close the rig after an error")
