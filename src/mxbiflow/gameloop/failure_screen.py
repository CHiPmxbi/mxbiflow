"""What the rig shows after a failure, until a person stops the run."""

from collections.abc import Callable

import pygame
from pygame import Event, Surface

from ..core.context import MXBIFlow
from ..scene import Scene
from ..utils.logger import logger
from .shortcuts import QUIT_KEYS

_FPS = 30


class FailureScreen:
    """Keeps the animals from seeing the desktop after a failure.

    ``show`` draws the first frame, ``wait_until_stopped`` keeps the window open. It
    shows a scene, or a black screen without one and as soon as the scene fails.

    ``open_window`` opens the run's window, for a failure after it was closed.
    """

    def __init__(self, mxbiflow: MXBIFlow, open_window: Callable[[], Surface]) -> None:
        self._mxbiflow = mxbiflow
        self._open_window = open_window
        self._clock = pygame.time.Clock()
        self._window: Surface | None = None
        self._scene: Scene | None = None
        self._stopped = False

    @property
    def shown(self) -> bool:
        return self._window is not None

    def stop(self) -> None:
        """End the wait; a wait that starts later ends at once."""
        self._stopped = True

    def show(self, scene: type[Scene] | None = None) -> None:
        """Show ``scene`` in the open window, or in a new one.

        Without a display, nothing is shown.
        """
        if scene is not None:
            try:
                self._scene = scene(self._mxbiflow)
                self._scene.start()
            except Exception:  # noqa: BLE001 - the black screen is always there
                self._go_black()
        try:
            window = pygame.display.get_surface() if pygame.display.get_init() else None
            self._window = window or self._open_window()
            self._run_frame(self._window)
        except pygame.error:
            logger.exception("no window to show the failure in")
            self._window = None

    def wait_until_stopped(self) -> None:
        """Keep the window open until a person stops the run, then close it."""
        if self._window is not None and not self._stopped:
            logger.error("the run failed: the rig waits until a person stops the run")
        try:
            while self._window is not None and not self._stopped:
                self._clock.tick(_FPS)
                self._run_frame(self._window)
        finally:
            self._window = None
            pygame.display.quit()

    def _run_frame(self, window: Surface) -> None:
        events = pygame.event.get()
        if any(_stops(event) for event in events):
            self._stopped = True
        window.fill((0, 0, 0))
        if self._scene is not None:
            try:
                for event in events:
                    self._scene.handle_event(event)
                self._scene.update(1 / _FPS)
                self._mxbiflow.update()
                self._scene.draw(window)
            except Exception:  # noqa: BLE001 - the black screen is always there
                self._go_black()
                window.fill((0, 0, 0))
        pygame.display.flip()

    def _go_black(self) -> None:
        logger.exception("the fault fallback scene failed: the screen goes black")
        self._scene = None


def _stops(event: Event) -> bool:
    return event.type == pygame.QUIT or (
        event.type == pygame.KEYDOWN and event.key in QUIT_KEYS
    )
