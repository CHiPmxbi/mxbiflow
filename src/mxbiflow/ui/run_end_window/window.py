"""Opens the run end window in place of the game's, updates it and closes it."""

import time
from types import TracebackType
from typing import Self

import pygame

from ...gameloop.game import Game
from ...infra.post_processing import SessionSummary, summarize
from ...infra.progress import Progress
from ...utils.logger import logger
from .canvas import Canvas
from .view import Button, Countdown, WindowContent, button_at, draw

_FPS = 10
_REDRAW_S = 0.1
_HOLD_S = 15.0


class RunEndWindow:
    """Shows ``summary`` and the steps of ``progress`` until ``close``.

    Without a display, nothing is shown.
    """

    def __init__(
        self,
        summary: SessionSummary,
        progress: Progress,
        *,
        size: tuple[int, int],
        fullscreen: bool,
    ) -> None:
        self.summary = summary
        self._progress = progress
        self._clock = pygame.time.Clock()
        self._drawn_at = 0.0
        self._drawn_states: list[str] = []
        self._canvas: Canvas | None = None
        try:
            pygame.display.init()
            pygame.font.init()
            self._canvas = Canvas(
                pygame.display.set_mode(size, pygame.FULLSCREEN if fullscreen else 0)
            )
        except pygame.error as error:
            logger.warning("run end window unavailable: %s", error)

    def show(self) -> None:
        """Show the steps as they are now, progress within a step every 0.1 seconds.

        The steps wait for it, so what goes wrong here only closes the window.
        """
        if self._canvas is None:
            return
        states = [step.state for step in self._progress.steps]
        if (
            states == self._drawn_states
            and time.monotonic() - self._drawn_at < _REDRAW_S
        ):
            return
        try:
            pygame.event.get()
            self._draw(self._canvas)
        except Exception:  # noqa: BLE001 - the upload matters more
            logger.exception("the run end window failed")
            self.close()
        self._drawn_at = time.monotonic()
        self._drawn_states = states

    def count_down(self, seconds: float = _HOLD_S, *, buttons: bool = False) -> None:
        """Show the outcome for ``seconds``.

        With ``buttons``, a person can close it sooner or stop the countdown; it then
        stays until they close it.
        """
        if self._canvas is None:
            return
        if buttons:
            pygame.mouse.set_visible(True)
            pygame.event.clear()  # an animal's last touches
        countdown = Countdown(seconds)
        while not countdown.over:
            match _pressed_button(self._canvas, countdown):
                case Button.CLOSE if buttons:
                    return
                case Button.STOP_COUNTDOWN if buttons:
                    countdown.stop()
                case _:
                    pass
            self._draw(self._canvas, countdown, buttons=buttons)
            self._clock.tick(_FPS)

    def go_black(self) -> None:
        """Leave the window open and black, for the game to close."""
        if self._canvas is not None:
            self._canvas.fill((0, 0, 0))
            pygame.display.flip()
        self._canvas = None

    def close(self) -> None:
        self._canvas = None
        pygame.display.quit()

    def _draw(
        self,
        canvas: Canvas,
        countdown: Countdown | None = None,
        *,
        buttons: bool = False,
    ) -> None:
        content = WindowContent(
            summary=self.summary,
            steps=self._progress.steps,
            countdown=countdown,
            buttons=buttons,
        )
        draw(canvas, content)
        pygame.display.flip()


class FinishWindow:
    """Shows the run's summary and ``progress`` on the rig's own screen in its ``with``
    block, which does the steps after the run.

    When the block ends without an error the window shows the outcome 15 seconds longer.
    After an error it is black, until ``game`` closes it. cogmote shows the same steps
    without it.
    """

    def __init__(self, game: Game, progress: Progress) -> None:
        self._game = game
        self._progress = progress
        self._window: RunEndWindow | None = None

    def __enter__(self) -> Self:
        self._window = open_run_end_window(self._game, self._progress)
        self._window.show()
        self._progress.on_change(self._window.show)
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if self._window is None:
            return
        if isinstance(error, Exception):
            self._window.go_black()
            return
        if error is None:
            self._window.count_down()
        self._window.close()


def show_summary(game: Game) -> None:
    """Show what the animals did in the run ``game`` played, on the rig screen.

    It closes by itself unless someone stops the countdown.
    """
    window = open_run_end_window(game, Progress())
    try:
        window.count_down(buttons=True)
    finally:
        window.close()


def open_run_end_window(game: Game, progress: Progress) -> RunEndWindow:
    """Open the window in place of the one ``game`` played in."""
    mxbiflow = game.mxbiflow
    screen = mxbiflow.mxbi.screen_size
    return RunEndWindow(
        summarize(mxbiflow.session, mxbiflow.trials),
        progress,
        size=(screen.width, screen.height),
        fullscreen=game.session.config.fullscreen,
    )


def _pressed_button(canvas: Canvas, countdown: Countdown) -> Button | None:
    """The button pressed since the last call; closing the window counts as Close."""
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            return Button.CLOSE
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            button = button_at(canvas, event.pos, countdown)
            if button is not None:
                return button
    return None
