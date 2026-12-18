"""The window shown on the rig after a run: the summary and the steps.

It replaces the game loop's window, is drawn again when a step changes and stays a
little longer once they are done. :class:`FinishWindow` shows it while the steps after
a run started by cogmote are done, and ignores input, since an animal may touch it;
:func:`show_summary` shows it after a local run, with buttons to close it and to stop the
countdown.

The layout is made for a 1024x600 screen and scales to others. Its font is the bundled
DejaVu Sans (``fonts/``, its licence alongside).
"""

import time
from collections.abc import Callable, Sequence
from datetime import datetime
from enum import Enum
from functools import cache
from pathlib import Path
from types import TracebackType
from typing import Self

import pygame

from ..gameloop.game import Game
from ..infra.post_processing import AnimalSummary, SessionSummary, summarize
from ..infra.progress import Progress, StepProgress
from ..utils.logger import logger

_FPS = 10
_REDRAW_S = 0.1
_HOLD_S = 15.0
_FONTS = Path(__file__).parent / "fonts"
#: The screen the layout is drawn for; other sizes scale it.
_DESIGN = (1024, 600)

_BACKGROUND = (17, 20, 24)
_CARD = (27, 31, 37)
_LINE = (45, 51, 60)
_TEXT = (232, 234, 237)
_MUTED = (140, 147, 158)
_FAINT = (88, 95, 106)
_GREEN = (74, 196, 128)
_RED = (238, 99, 89)
_AMBER = (240, 180, 70)

Color = tuple[int, int, int]


class _Button(Enum):
    STOP_COUNTDOWN = "Stop countdown"
    CLOSE = "Close"


class RunEndWindow:
    """Shows ``summary`` and the steps after the run until :meth:`close`.

    ``steps`` returns the steps as they are now; a run without any shows only the
    summary. Without a display, nothing is shown.
    """

    def __init__(
        self,
        summary: SessionSummary,
        *,
        steps: Callable[[], Sequence[StepProgress]] = tuple,
        size: tuple[int, int],
        fullscreen: bool,
    ) -> None:
        self.summary = summary
        self._steps = steps
        self._clock = pygame.time.Clock()
        self._drawn_at = 0.0
        self._drawn_states: list[str] = []
        self._surface: pygame.Surface | None = None
        try:
            pygame.display.init()
            pygame.font.init()
            self._surface = pygame.display.set_mode(
                size, pygame.FULLSCREEN if fullscreen else 0
            )
        except pygame.error as error:
            logger.warning("run end window unavailable: %s", error)

    def show(self) -> None:
        """Show the steps as they are now, progress within a step every 0.1 seconds.

        The steps wait for it, so what goes wrong here only closes the window.
        """
        if self._surface is None:
            return
        steps = self._steps()
        states = [step.state for step in steps]
        if (
            states == self._drawn_states
            and time.monotonic() - self._drawn_at < _REDRAW_S
        ):
            return
        try:
            pygame.event.get()
            draw(self._surface, self.summary, steps, finished=False)
            pygame.display.flip()
        except Exception:  # noqa: BLE001 - the upload matters more
            logger.exception("the run end window failed")
            self.close()
        self._drawn_at = time.monotonic()
        self._drawn_states = states

    def count_down(self, hold_s: float = _HOLD_S, *, buttons: bool = False) -> None:
        """Show the outcome for ``hold_s`` seconds.

        With ``buttons``, a person can close it sooner or stop the countdown; it then
        stays until they close it.
        """
        if self._surface is None:
            return
        if buttons:
            pygame.mouse.set_visible(True)
            pygame.event.clear()  # an animal's last touches
        closes_at: float | None = time.monotonic() + hold_s
        while closes_at is None or time.monotonic() < closes_at:
            closing_s = None if closes_at is None else closes_at - time.monotonic()
            for event in pygame.event.get():
                if not buttons:
                    continue
                if event.type == pygame.QUIT:
                    return
                if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
                    continue
                pressed = _Canvas(self._surface).button_at(
                    event.pos, counting=closes_at is not None
                )
                if pressed is _Button.CLOSE:
                    return
                if pressed is _Button.STOP_COUNTDOWN:
                    closes_at = closing_s = None
            draw(
                self._surface,
                self.summary,
                self._steps(),
                finished=True,
                closing_s=closing_s,
                hold_s=hold_s,
                buttons=buttons,
            )
            pygame.display.flip()
            self._clock.tick(_FPS)

    def close(self) -> None:
        self._surface = None
        pygame.display.quit()


def open_run_end_window(
    game: Game,
    summary: SessionSummary,
    *,
    steps: Callable[[], Sequence[StepProgress]] = tuple,
) -> RunEndWindow:
    """Open the window in place of the one ``game`` played in."""
    screen = game.mxbiflow.mxbi.screen_size
    return RunEndWindow(
        summary,
        steps=steps,
        size=(screen.width, screen.height),
        fullscreen=game.session.config.fullscreen,
    )


class FinishWindow:
    """Shows the run's summary and ``progress`` on the rig's own screen in its ``with``
    block, which does the steps after the run.

    When the block ends without an error the window shows the outcome 15 seconds longer,
    else it closes at once. cogmote shows the same steps without it.
    """

    def __init__(self, game: Game, progress: Progress) -> None:
        self._game = game
        self._progress = progress
        self._window: RunEndWindow | None = None

    def __enter__(self) -> Self:
        mxbiflow = self._game.mxbiflow
        progress = self._progress
        self._window = open_run_end_window(
            self._game,
            summarize(mxbiflow.session, mxbiflow.trials),
            steps=lambda: progress.steps,
        )
        self._window.show()
        progress.on_change(self._window.show)
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if self._window is None:
            return
        if error is None:
            self._window.count_down()
        self._window.close()


def show_summary(game: Game) -> None:
    """Show what the animals did in the run ``game`` played, on the rig screen.

    It closes by itself unless someone stops the countdown.
    """
    mxbiflow = game.mxbiflow
    window = open_run_end_window(game, summarize(mxbiflow.session, mxbiflow.trials))
    try:
        window.count_down(buttons=True)
    finally:
        window.close()


def draw(
    surface: pygame.Surface,
    summary: SessionSummary,
    steps: Sequence[StepProgress],
    *,
    finished: bool,
    closing_s: float | None = None,
    hold_s: float = _HOLD_S,
    buttons: bool = False,
) -> None:
    """Draw the run end, ``finished`` once the steps are done.

    ``closing_s`` is the time left of ``hold_s``, ``None`` without a countdown.
    """
    _Canvas(surface).draw(
        summary,
        steps,
        finished=finished,
        closing_s=closing_s,
        hold_s=hold_s,
        buttons=buttons,
    )


@cache
def _font(size: int, bold: bool) -> pygame.font.Font:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return pygame.font.Font(_FONTS / name, size)


class _Canvas:
    """Draws on ``surface`` in the units of :data:`_DESIGN`."""

    def __init__(self, surface: pygame.Surface) -> None:
        self._surface = surface
        width, height = surface.get_size()
        self._scale = min(width / _DESIGN[0], height / _DESIGN[1])
        self._width = round(width / self._scale)
        self._height = round(height / self._scale)

    def _px(self, value: float) -> int:
        return round(value * self._scale)

    def _text(
        self,
        value: str,
        x: float,
        y: float,
        *,
        size: int,
        color: Color,
        bold: bool = False,
        right: bool = False,
        width: float | None = None,
    ) -> pygame.Rect:
        """Draw ``value`` with its top left (or top right) at x, y; return its box."""
        font = _font(self._px(size), bold)
        if width is not None:
            value = _fit(value, font, self._px(width))
        image = font.render(value, True, color)
        box = image.get_rect()
        if right:
            box.topright = (self._px(x), self._px(y))
        else:
            box.topleft = (self._px(x), self._px(y))
        self._surface.blit(image, box)
        return box

    def _rect(
        self,
        color: Color,
        x: float,
        y: float,
        width: float,
        height: float,
        *,
        radius: float,
    ) -> None:
        box = (self._px(x), self._px(y), self._px(width), self._px(height))
        pygame.draw.rect(self._surface, color, box, border_radius=self._px(radius))

    def draw(
        self,
        summary: SessionSummary,
        steps: Sequence[StepProgress],
        *,
        finished: bool,
        closing_s: float | None,
        hold_s: float,
        buttons: bool,
    ) -> None:
        self._surface.fill(_BACKGROUND)
        self._banner(summary, steps, finished=finished)
        top, bottom, gap = 128.0, 528.0, 20.0
        if steps:
            width = (self._width - 48 - gap) / 2
            self._animals(summary.animals, 24, top, width, bottom - top)
            self._steps(steps, 24 + width + gap, top, width, bottom - top)
        else:
            self._animals(summary.animals, 24, top, self._width - 48, bottom - top)
        if buttons:
            self._buttons(counting=closing_s is not None)
            self._closing_left(closing_s, hold_s)
        elif closing_s is not None:
            self._closing(closing_s, hold_s)

    def button_at(self, position: tuple[int, int], *, counting: bool) -> _Button | None:
        for button, box in self._button_boxes(counting=counting).items():
            if box.collidepoint(position):
                return button
        return None

    def _button_boxes(self, *, counting: bool) -> dict[_Button, pygame.Rect]:
        """Where the buttons are on the surface; there is a countdown to stop
        only while ``counting``."""
        y, height, right = self._height - 62, 48, self._width - 24
        boxes = {_Button.CLOSE: (right - 140, y, 140, height)}
        if counting:
            boxes[_Button.STOP_COUNTDOWN] = (right - 140 - 16 - 190, y, 190, height)
        return {
            button: pygame.Rect([self._px(value) for value in box])
            for button, box in boxes.items()
        }

    def _buttons(self, *, counting: bool) -> None:
        font = _font(self._px(18), True)
        for button, box in self._button_boxes(counting=counting).items():
            primary = button is _Button.CLOSE
            pygame.draw.rect(
                self._surface,
                _TEXT if primary else _LINE,
                box,
                border_radius=self._px(8),
            )
            label = font.render(button.value, True, _BACKGROUND if primary else _TEXT)
            self._surface.blit(label, label.get_rect(center=box.center))

    def _banner(
        self, summary: SessionSummary, steps: Sequence[StepProgress], *, finished: bool
    ) -> None:
        right = self._width - 44
        self._rect(_CARD, 24, 24, self._width - 48, 84, radius=10)
        failed = sum(step.state == "failed" for step in steps)
        if not finished:
            current = min(sum(step.state == "done" for step in steps) + 1, len(steps))
            color, heading = _AMBER, "Finishing the run"
            note = "Keep the rig on"
            if steps:
                note = f"Step {current} of {len(steps)}  ·  keep the rig on"
        elif failed:
            color, heading = _RED, f"{failed} of {len(steps)} steps failed"
            note = "Details below"
        else:
            color, heading = _GREEN, "Run finished"
            note = "All steps done" if steps else ""
        self._text(
            f"Session #{summary.session_id}",
            right,
            36,
            size=30,
            color=_TEXT,
            bold=True,
            right=True,
        )
        duration = self._text(
            f"  ·  {_duration(summary.duration_seconds)}",
            right,
            76,
            size=16,
            color=_MUTED,
            right=True,
        )
        times = f"{_clock(summary.started_at)} – {_clock(summary.ended_at)}"
        span = self._text(
            times,
            duration.left / self._scale,
            74,
            size=18,
            color=_TEXT,
            bold=True,
            right=True,
        )
        room = span.left / self._scale - 44 - 24
        self._text(heading, 44, 36, size=30, color=color, bold=True, width=room)
        self._text(note, 44, 76, size=16, color=_MUTED, width=room)

    def _animals(
        self,
        animals: Sequence[AnimalSummary],
        x: float,
        y: float,
        width: float,
        height: float,
    ) -> None:
        self._rect(_CARD, x, y, width, height, radius=10)
        self._text("ANIMALS", x + 20, y + 18, size=13, color=_MUTED, bold=True)
        columns = [x + 20, x + width * 0.33, x + width * 0.51, x + width * 0.70]
        for column, label in zip(
            columns[1:], ["Trials", "Correct", "Level"], strict=True
        ):
            self._text(label, column, y + 48, size=13, color=_FAINT)
        row_y = y + 76
        rows = int((y + height - row_y) // 64)
        shown = animals if len(animals) <= rows else animals[: rows - 1]
        for animal in shown:
            self._line(x + 20, row_y - 8, x + width - 20)
            if animal.trials == 0:
                self._text(
                    animal.name,
                    columns[0],
                    row_y,
                    size=20,
                    color=_FAINT,
                    bold=True,
                    width=columns[1] - columns[0] - 8,
                )
                self._text(
                    "did not come in", columns[1], row_y + 4, size=15, color=_FAINT
                )
                row_y += 52
                continue
            self._text(
                animal.name,
                columns[0],
                row_y,
                size=20,
                color=_TEXT,
                bold=True,
                width=columns[1] - columns[0] - 8,
            )
            self._text(
                f"{_duration(animal.duration_seconds)} in the cage",
                columns[0],
                row_y + 26,
                size=13,
                color=_MUTED,
            )
            self._text(str(animal.trials), columns[1], row_y, size=20, color=_TEXT)
            accuracy = "–" if animal.accuracy is None else f"{animal.accuracy:.0%}"
            self._text(accuracy, columns[2], row_y, size=20, color=_TEXT)
            if animal.stages:
                stage = animal.stages[-1]
                changed = stage.initial_level != stage.final_level
                if stage.final_level is None:
                    level = "–"
                elif changed:
                    level = f"{stage.initial_level} → {stage.final_level}"
                else:
                    level = str(stage.final_level)
                self._text(
                    level,
                    columns[3],
                    row_y,
                    size=20,
                    color=_GREEN if changed else _TEXT,
                    bold=True,
                )
                more = f" +{len(animal.stages) - 1}" if len(animal.stages) > 1 else ""
                self._text(
                    stage.name + more,
                    columns[3],
                    row_y + 26,
                    size=13,
                    color=_MUTED,
                    width=x + width - 20 - columns[3],
                )
            row_y += 64
        if len(shown) < len(animals):
            self._line(x + 20, row_y - 8, x + width - 20)
            self._text(
                f"and {len(animals) - len(shown)} more",
                columns[0],
                row_y,
                size=15,
                color=_MUTED,
            )

    def _steps(
        self,
        steps: Sequence[StepProgress],
        x: float,
        y: float,
        width: float,
        height: float,
    ) -> None:
        self._rect(_CARD, x, y, width, height, radius=10)
        self._text("AFTER THE RUN", x + 20, y + 18, size=13, color=_MUTED, bold=True)
        text_x, text_width = x + 54, width - 54 - 20
        row_y = y + 52
        for step in steps:
            self._icon(step.state, x + 32, row_y + 11)
            color = _FAINT if step.state == "waiting" else _TEXT
            self._text(
                step.step.label,
                text_x,
                row_y,
                size=17,
                color=color,
                bold=step.state == "running",
                width=text_width,
            )
            row_y += 28
            if step.state == "running" and step.total:
                done = min(step.done / step.total, 1.0)
                bar = text_width - 110
                self._rect(_LINE, text_x, row_y + 2, bar, 8, radius=4)
                if done:
                    self._rect(_AMBER, text_x, row_y + 2, bar * done, 8, radius=4)
                self._text(
                    _amount(step),
                    x + width - 20,
                    row_y - 3,
                    size=14,
                    color=_MUTED,
                    right=True,
                )
                row_y += 22
            if step.state == "failed":
                self._text(
                    step.reason or "failed",
                    text_x,
                    row_y - 4,
                    size=14,
                    color=_RED,
                    width=text_width,
                )
                row_y += 22
            row_y += 8

    def _icon(self, state: str, cx: float, cy: float) -> None:
        surface, center, radius = (
            self._surface,
            (self._px(cx), self._px(cy)),
            self._px(10),
        )
        if state in ("done", "failed"):
            pygame.draw.circle(
                surface, _GREEN if state == "done" else _RED, center, radius
            )
            stroke = max(self._px(3), 1)
            if state == "done":
                points = [(cx - 5, cy), (cx - 1, cy + 4), (cx + 5, cy - 4)]
                pygame.draw.lines(
                    surface,
                    _BACKGROUND,
                    False,
                    [(self._px(a), self._px(b)) for a, b in points],
                    stroke,
                )
            else:
                for dx, dy in ((4, 4), (4, -4)):
                    start = (self._px(cx - dx), self._px(cy - dy))
                    end = (self._px(cx + dx), self._px(cy + dy))
                    pygame.draw.line(surface, _BACKGROUND, start, end, stroke)
        elif state == "running":
            pygame.draw.circle(surface, _AMBER, center, radius, max(self._px(3), 1))
            pygame.draw.circle(surface, _AMBER, center, self._px(4))
        else:
            pygame.draw.circle(surface, _FAINT, center, radius, max(self._px(2), 1))

    def _closing_left(self, closing_s: float | None, hold_s: float) -> None:
        """The countdown at the left, where the buttons leave room."""
        y = self._height - 49
        if closing_s is None:
            self._text(
                "Stays open until closed", 24, y, size=20, color=_MUTED, bold=True
            )
            return
        box = self._text(
            f"Closing in {round(closing_s)} s", 24, y, size=20, color=_TEXT, bold=True
        )
        self._closing_bar(
            box.right / self._scale + 20, box.centery / self._scale, closing_s, hold_s
        )

    def _closing(self, closing_s: float, hold_s: float) -> None:
        y = self._height - 44
        box = self._text(
            f"Closing in {round(closing_s)} s",
            self._width - 24,
            y,
            size=20,
            color=_TEXT,
            bold=True,
            right=True,
        )
        self._closing_bar(
            box.left / self._scale - 20 - 160,
            box.centery / self._scale,
            closing_s,
            hold_s,
        )

    def _closing_bar(
        self, x: float, center_y: float, closing_s: float, hold_s: float
    ) -> None:
        self._rect(_LINE, x, center_y - 3, 160, 6, radius=3)
        left = closing_s / hold_s if hold_s else 0.0
        if left:
            self._rect(_MUTED, x, center_y - 3, 160 * left, 6, radius=3)

    def _line(self, x: float, y: float, end: float) -> None:
        pygame.draw.line(
            self._surface,
            _LINE,
            (self._px(x), self._px(y)),
            (self._px(end), self._px(y)),
        )


def _fit(value: str, font: pygame.font.Font, width: int) -> str:
    """Cut ``value`` with an ellipsis so it renders within ``width`` pixels."""
    if font.size(value)[0] <= width:
        return value
    while value and font.size(value + "…")[0] > width:
        value = value[:-1]
    return value.rstrip() + "…"


def _amount(step: StepProgress) -> str:
    done, total = step.done, step.total or 0
    if step.in_bytes:
        return f"{done / 1e9:.1f} / {total / 1e9:.1f} GB"
    return f"{done:.0f} / {total:.0f}"


def _clock(moment: datetime | None) -> str:
    return "–" if moment is None else moment.astimezone().strftime("%H:%M")


def _duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m {secs}s"
