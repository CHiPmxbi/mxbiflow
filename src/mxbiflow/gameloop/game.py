import signal
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

import pygame
from pygame import Event

from mxbiflow.driver import MXBI, MXBIModel

from ..core.configuration import Configuration
from ..core.context import MXBIFlow
from ..errors import DeviceFailed, RunRefused
from ..models.session import Session
from ..scene import SceneManager
from ..utils.atomic_write import atomic_write
from ..utils.logger import logger
from .controls import Controls
from .detector_bridge import DetectorBridge
from .scheduler import Scheduler
from .shortcuts import handle_key


@dataclass(frozen=True)
class Result:
    path: Path
    started_at: datetime
    ended_at: datetime


class Game:
    """One prepared run. No scene begins before run()."""

    def __init__(
        self,
        configuration: Configuration,
        session: Session,
        scene_manager: SceneManager,
        detector_bridge: DetectorBridge,
        mxbi: MXBI,
    ) -> None:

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

        self._clock = pygame.time.Clock()
        self._open = False
        self._played = False

    def __enter__(self) -> Self:
        """Open the window and the hardware, then start the session.

        Raises ``RunRefused`` when the hardware does not open or the session cannot start.
        """
        self._open = True
        try:
            self._screen = self._open_window()
            self._detector_bridge.register()
            self._open_hardware()

            # Last: hardware that does not open takes no session number.
            self._session.start()
            if self._mxbi.camera:
                self._mxbi.camera.output = self._session.absolute_data_path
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
        """Release remaining resources without hiding the original error."""
        if error is None:
            self._close()
            return
        self._close_after_error()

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
    def hardware(self) -> MXBIModel:
        """Local hardware settings held under the experiment lock."""
        return self._configuration.hardware

    @property
    def session(self) -> Session:
        return self._session

    @property
    def controls(self) -> Controls:
        """What the rig's operator can do to the run, such as ending it."""
        return self._controls

    def run(self, *, on_update: Callable[[], None] | None = None) -> Result:
        if not self._open or self._played:
            raise RuntimeError("open the experiment first with game")
        self._played = True
        previous = signal.signal(signal.SIGTERM, lambda *_: self._terminate())
        started = datetime.now(UTC)
        try:
            self._start_first_scene()
            while not self._controls.quit_requested:
                self._run_frame(on_update)
            scene = self._scene_manager.current
            if scene is not None and scene.running:
                scene.quit()
        except BaseException as error:
            if isinstance(error, DeviceFailed):
                try:
                    self._scheduler.end_trial()
                except Exception:  # noqa: BLE001 - preserve the original device error
                    logger.exception("cannot save interrupted trial")
            self._close_after_error()
            raise
        finally:
            signal.signal(signal.SIGTERM, previous)
        self._close(normal=True)
        assert self._session.end_at is not None
        return Result(self.session.absolute_data_path, started, self._session.end_at)

    def _terminate(self) -> None:
        self._controls.quit()

    def _run_frame(self, on_update: Callable[[], None] | None) -> None:
        dt = self._clock.tick(self._session.config.max_fps) / 1000.0

        self._mxbi.check()
        self._detector_bridge.emit_pygame_event()
        if on_update is not None:
            on_update()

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

    def _handle_event(self, event: Event) -> None:
        match event.type:
            case pygame.QUIT:
                self._controls.quit()
            case pygame.KEYDOWN:
                handle_key(event.key, self._controls, self._detector_bridge)
            case _:
                pass

    def _close(self, *, normal: bool = False) -> None:
        """End the session and close the rig; does nothing when it is closed."""
        if not self._open:
            return
        self._open = False
        # Runs from the last line to the first, all of them even when one fails.
        with ExitStack() as closing:
            closing.callback(pygame.display.quit)
            closing.callback(self._mxbi.quit)
            closing.callback(self._mxbiflow.timer.cancel_all)
            if self._session.start_at is not None:
                self._session.end()
                # Both failure and success have an end time. Only a returned loop
                # can leave proof of normal completion before slow rig cleanup.
                if normal:
                    assert self._session.end_at is not None
                    atomic_write(
                        self._session.absolute_data_path / ".normal-end",
                        self._session.end_at.isoformat(),
                    )

    def _close_after_error(self) -> None:
        """Close, and only log what fails: the error that ended the run counts."""
        try:
            self._close()
        except Exception:  # noqa: BLE001 - never mask the error that ended the run
            logger.exception("cannot close the rig after an error")
