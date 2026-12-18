import signal
from contextlib import ExitStack
from datetime import UTC, datetime
from types import TracebackType
from typing import Protocol, Self

import pygame
from pygame import Event

from mxbiflow.driver import MXBI

from ..commands import CommandRegistry
from ..core.configuration import Configuration
from ..core.context import MXBIFlow
from ..core.path import get_data_dir_path, get_run_config_path
from ..models.session import Session
from ..scene import SceneManager
from ..scene.idle.idle import IDLE
from ..utils.logger import logger
from .builtin_commands import builtin_commands
from .detector_bridge import DetectorBridge
from .scheduler import Scheduler
from .shortcuts import ShortcutRegistry, register_default_shortcuts


class RemoteControl(Protocol):
    """Runs the commands that arrive from outside the rig, once per frame."""

    def poll(self) -> None: ...

    def close(self) -> None: ...


class Game:
    """One run: ``with game:`` opens the rig and starts the session, :meth:`play` runs it.

    Creating a ``Game`` only puts its parts together. The rig closes and the session ends
    as soon as :meth:`play` returns or fails, or when the ``with`` block ends before that.
    """

    def __init__(
        self,
        session: Session,
        scene_manager: SceneManager,
        detector_bridge: DetectorBridge,
        mxbi: MXBI,
    ) -> None:
        self._scene_manager = scene_manager
        if session.default_scene:
            self._scene_manager.default_scene = session.default_scene
        if session.fault_fallback:
            self._scene_manager.fault_fallback = session.fault_fallback

        self._session = session
        self._mxbi = mxbi
        self._aplayer = self._mxbi.aplayer
        self._detector_bridge = detector_bridge

        self._mxbiflow = MXBIFlow(self._session, self._mxbi)
        self._scheduler = Scheduler(self._mxbiflow, self._scene_manager)

        self._shortcuts = ShortcutRegistry()
        register_default_shortcuts(
            self._shortcuts,
            on_quit=self.request_quit,
            on_capture=self._capture_screen,
            detector_bridge=self._detector_bridge,
            manual_control=self._scheduler,
        )

        builtins = builtin_commands(
            scheduler=self._scheduler,
            rewarder=self._mxbi.rewarder,
            on_capture=self._capture_screen,
            on_quit=self.request_quit,
            stages=[name for name in scene_manager.scenes if name != IDLE.name()],
        )
        self._commands = CommandRegistry(builtins)
        self._remote_control: RemoteControl | None = None

        self._clock = pygame.time.Clock()
        self._open = False
        self._running = True

    def __enter__(self) -> Self:
        """Open the window and the hardware, then start the session.

        Raises :class:`~mxbiflow.errors.RunRefused` when the session cannot start.
        """
        self._open = True
        try:
            self._screen = self._open_window()
            self._detector_bridge.register()
            self._mxbi.begin()
            self._start_first_scene()
            # Last: hardware that does not open takes no session number.
            self._session.start(get_data_dir_path())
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
        """Close what is still open: the block ended before :meth:`play`."""
        if error is None:
            self._close()
        else:
            self._close_after_error()

    def _open_window(self) -> pygame.Surface:
        if not pygame.display.get_init():
            pygame.display.init()
        size = self._mxbi.screen_size
        flags = pygame.FULLSCREEN if self._session.fullscreen else 0
        screen = pygame.display.set_mode((size.width, size.height), flags)
        if self._session.hide_cursor:
            pygame.mouse.set_visible(False)
        return screen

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
    def commands(self) -> CommandRegistry:
        """mxbiflow's commands, for a :class:`RemoteControl`; an experiment registers its
        own here, before :meth:`play`."""
        return self._commands

    def set_remote_control(self, remote_control: RemoteControl) -> None:
        """Poll ``remote_control`` once per frame, and close it when the run quits."""
        self._remote_control = remote_control

    def play(self) -> None:
        """Run the experiment until it quits.

        SIGTERM quits it like the quit command.

        ``config/run.json`` gets the run's configuration at the start, and once more
        after the run with the subjects' progress: a next start by hand begins there. A
        crashed run leaves the first.
        """
        if not self._open:
            raise RuntimeError("open the game first: with game: game.play()")
        signal.signal(signal.SIGTERM, lambda *_: self.request_quit())
        self._save_configuration()
        try:
            while self._running:
                self._run_frame()
            # The trial that is still running is saved here.
            if self._scene_manager.current is not None:
                self._scene_manager.current.quit()
        except BaseException:
            self._close_after_error()
            raise
        self._close()
        self._save_configuration()

    def _run_frame(self) -> None:
        dt = self._clock.tick(self._session.max_fps) / 1000.0

        self._detector_bridge.emit_pygame_event()
        if self._remote_control is not None:
            self._remote_control.poll()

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

    def _save_configuration(self) -> None:
        configuration = Configuration(
            session=self._session.config, hardware=self._session.mxbi_config
        )
        configuration.with_subjects(self._session.subjects()).write(
            get_run_config_path()
        )

    def _handle_event(self, event: Event) -> None:
        match event.type:
            case pygame.QUIT:
                self._running = False
            case pygame.KEYDOWN:
                self._handle_keyboard_event(event)
            case _:
                pass

    def _handle_keyboard_event(self, event: Event) -> None:
        self._shortcuts.handle_event(event)

    def request_quit(self) -> None:
        """End :meth:`play` after the current frame."""
        self._running = False

    def _capture_screen(self) -> None:
        screenshot_dir = self._session.absolute_screenshot_data_path
        screenshot_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
        screenshot_path = screenshot_dir / f"screen_{timestamp}.png"

        pygame.image.save(self._screen, screenshot_path)
        logger.info("screen captured: %s", screenshot_path)

    def _close(self) -> None:
        """End the session and close the rig; does nothing when it is closed."""
        if not self._open:
            return
        self._open = False
        # Runs from the last line to the first, all of them even when one fails.
        with ExitStack() as closing:
            closing.callback(pygame.display.quit)
            closing.callback(self._mxbi.quit)
            closing.callback(self._mxbiflow.close)
            if self._remote_control is not None:
                closing.callback(self._remote_control.close)
            if self._session.start_at is not None:
                closing.callback(self._session.end)

    def _close_after_error(self) -> None:
        """Close, and only log what fails: the error that ended the run counts."""
        try:
            self._close()
        except Exception:  # noqa: BLE001 - never mask the error that ended the run
            logger.exception("cannot close the rig after an error")
