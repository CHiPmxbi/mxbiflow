import signal
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

import pygame
from pygame import Event

from mxbiflow.driver import MXBI

from ..commands import CommandRegistry
from ..core.configuration import Configuration
from ..core.context import MXBIFlow, set_mxbiflow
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
    def __init__(
        self,
        session: Session,
        scene_manager: SceneManager,
        detector_bridge: DetectorBridge,
        mxbi: MXBI,
    ) -> None:
        if not pygame.display.get_init():
            pygame.display.init()

        self._scene_manager = scene_manager
        if session.default_scene:
            self._scene_manager.default_scene = session.default_scene
        if session.fault_fallback:
            self._scene_manager.fault_fallback = session.fault_fallback

        self._session = session
        self._mxbi = mxbi
        self._aplayer = self._mxbi.aplayer

        self._detector_binder = detector_bridge
        self._detector_binder.start()

        self._scheduler = Scheduler(self._session, self._scene_manager)

        self._shortcuts = ShortcutRegistry()
        register_default_shortcuts(
            self._shortcuts,
            on_quit=self.request_quit,
            on_capture=self._capture_screen,
            detector_bridge=self._detector_binder,
            manual_control=self._scheduler,
        )

        builtins = builtin_commands(
            scheduler=self._scheduler,
            rewarder=self._mxbi.rewarder,
            on_capture=self._capture_screen,
            on_quit=self.request_quit,
            stages=[name for name in scene_manager.scenes if name != IDLE.name()],
        )
        self._commands = CommandRegistry([*builtins, *scene_manager.commands.commands])
        self._remote_control: RemoteControl | None = None
        self._on_start: list[Callable[[], None]] = []
        self._on_end: list[Callable[[], None]] = []

        self._mxbiflow = MXBIFlow(self._session, self._mxbi)

        set_mxbiflow(self._mxbiflow)

        flags = 0
        if session.fullscreen:
            flags |= pygame.FULLSCREEN

        self._screen = pygame.display.set_mode(
            (self._mxbi.screen_size.width, self._mxbi.screen_size.height),
            flags,
        )

        if session.hide_cursor:
            pygame.mouse.set_visible(False)

        self._clock = pygame.time.Clock()
        self._running = True

        self._mxbi.begin()
        self._scene_manager.init()

        if self._scene_manager.current is not None:
            self._session.set_current_scene(type(self._scene_manager.current).name())
        self._session.start(get_data_dir_path())

    @property
    def mxbiflow(self) -> MXBIFlow:
        """The run's state: its session, trials and hardware."""
        return self._mxbiflow

    @property
    def session(self) -> Session:
        return self._session

    @property
    def commands(self) -> CommandRegistry:
        """mxbiflow's commands and the experiment's, for a :class:`RemoteControl`."""
        return self._commands

    def set_remote_control(self, remote_control: RemoteControl) -> None:
        """Poll ``remote_control`` once per frame, and close it when the run quits."""
        self._remote_control = remote_control

    def on_start(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` when :meth:`play` starts, before the first frame."""
        self._on_start.append(callback)

    def on_end(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` when :meth:`play` has closed its window; not after a crash."""
        self._on_end.append(callback)

    def play(self) -> None:
        """Run the experiment until it quits.

        SIGTERM, as from ``systemctl stop``, quits it like the quit command;
        before this it ends the process.

        ``config/run.json`` gets the run's configuration now, and once more after
        the run with the subjects' progress (#307): a next start by hand begins
        there. A crashed run leaves the first.
        """
        self._scene_manager.check_start()
        signal.signal(signal.SIGTERM, lambda *_: self.request_quit())
        self._save_configuration()
        for callback in self._on_start:
            callback()
        while self._running:
            dt = self._clock.tick(self._session.max_fps) / 1000.0

            self._detector_binder.emit_pygame_event()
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
                self._session.set_current_scene(
                    type(self._scene_manager.current).name()
                )

            pygame.display.flip()

        self.quit()
        self._save_configuration()
        for callback in self._on_end:
            callback()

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

    def quit(self) -> None:
        if self._scene_manager.current is not None:
            self._scene_manager.current.quit()
        self._session.end()
        if self._remote_control is not None:
            self._remote_control.close()
        self._mxbiflow.close()
        self._mxbi.quit()
        if pygame.display.get_init():
            pygame.display.quit()
