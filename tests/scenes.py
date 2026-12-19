"""Scenes for tests."""

from pygame import Event, Surface

from mxbiflow.core.context import MXBIFlow
from mxbiflow.scene.idle.idle import IDLE
from mxbiflow.scene.scene import Scene


class HeadlessIdle(IDLE):
    """IDLE without assets, so tests need no display."""

    def __init__(self, mxbiflow: MXBIFlow) -> None:
        Scene.__init__(self, mxbiflow)

    def start(self) -> None:
        self._running = True

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None:
        pass

    def update(self, dt_s: float) -> None:
        pass

    def draw(self, screen: Surface) -> None:
        pass
