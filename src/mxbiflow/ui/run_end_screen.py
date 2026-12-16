"""The rig screen after a run: the summary and the steps, with no confirm step.

It replaces the game loop's window while the steps run on a worker thread and
stays a little longer once they are done, so the outcome can be read on the
rig or over VNC. Input is ignored; nothing waits for an operator.

The layout is made for the rigs' 1024x600 screen and scales to others. It uses
the bundled DejaVu Sans (``fonts/``, its licence alongside), so it looks the
same on every rig.
"""

import time
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import cache
from pathlib import Path
from threading import Thread

import pygame
from pymotego import Step

from ..gameloop.game import Game
from ..infra.post_processing import AnimalRun, RunSummary, run_summary
from ..utils.logger import logger

_FPS = 5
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


def show_run_end(
    summary: RunSummary,
    work: Callable[[], None],
    *,
    steps: Callable[[], Sequence[Step]] = tuple,
    size: tuple[int, int],
    fullscreen: bool,
    hold_s: float = 15.0,
) -> None:
    """Run ``work`` on a thread while showing ``summary`` and ``steps``; return once it is done.

    ``steps`` returns the steps after the run as they are now; a run without
    any shows only the summary.

    Without a display, ``work`` runs and nothing is shown.
    """
    worker = Thread(target=work, name="run-end")
    try:
        pygame.display.init()
        pygame.font.init()
        screen = pygame.display.set_mode(size, pygame.FULLSCREEN if fullscreen else 0)
    except pygame.error as error:
        logger.warning("run end screen unavailable: %s", error)
        worker.start()
        worker.join()
        return
    worker.start()
    clock = pygame.time.Clock()
    finished_at: float | None = None
    try:
        while finished_at is None or time.monotonic() - finished_at < hold_s:
            pygame.event.get()
            if finished_at is None and not worker.is_alive():
                finished_at = time.monotonic()
            closing_s = (
                None
                if finished_at is None
                else max(hold_s - (time.monotonic() - finished_at), 0.0)
            )
            draw(screen, summary, steps(), closing_s=closing_s, hold_s=hold_s)
            pygame.display.flip()
            clock.tick(_FPS)
    finally:
        worker.join()
        pygame.display.quit()


def show_summary(game: Game) -> None:
    """Show what the animals did in the run ``game`` played, on the rig screen."""
    flow = game.mxbiflow
    screen = flow.mxbi.screen_size
    show_run_end(
        run_summary(flow.session, flow.trials),
        lambda: None,
        size=(screen.width, screen.height),
        fullscreen=flow.session.fullscreen,
    )


def draw(
    screen: pygame.Surface,
    summary: RunSummary,
    steps: Sequence[Step],
    *,
    closing_s: float | None,
    hold_s: float = 15.0,
) -> None:
    """Draw the run end; ``closing_s`` is the time left once the steps are done."""
    _Screen(screen).draw(summary, steps, closing_s=closing_s, hold_s=hold_s)


@cache
def _font(size: int, bold: bool) -> pygame.font.Font:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return pygame.font.Font(_FONTS / name, size)


class _Screen:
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
        summary: RunSummary,
        steps: Sequence[Step],
        *,
        closing_s: float | None,
        hold_s: float,
    ) -> None:
        self._surface.fill(_BACKGROUND)
        self._banner(summary, steps, finished=closing_s is not None)
        top, bottom, gap = 128.0, 528.0, 20.0
        if steps:
            width = (self._width - 48 - gap) / 2
            self._animals(summary.animals, 24, top, width, bottom - top)
            self._steps(steps, 24 + width + gap, top, width, bottom - top)
        else:
            self._animals(summary.animals, 24, top, self._width - 48, bottom - top)
        if closing_s is not None:
            self._closing(closing_s, hold_s)

    def _banner(
        self, summary: RunSummary, steps: Sequence[Step], *, finished: bool
    ) -> None:
        right = self._width - 44
        self._rect(_CARD, 24, 24, self._width - 48, 84, radius=10)
        failed = sum(step.state == "failed" for step in steps)
        if not finished:
            current = min(sum(step.state == "done" for step in steps) + 1, len(steps))
            color, heading = _AMBER, "Finishing the run"
            note = f"Step {current} of {len(steps)}  ·  keep the rig on"
        elif failed:
            color, heading = _RED, f"{failed} of {len(steps)} steps failed"
            note = "Details below and in cogmote"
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
        animals: Sequence[AnimalRun],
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
                level = (
                    f"{stage.initial_level} → {stage.final_level}"
                    if changed
                    else str(stage.final_level)
                )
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
        steps: Sequence[Step],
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
                step.label or step.name,
                text_x,
                row_y,
                size=17,
                color=color,
                bold=step.state == "running",
                width=text_width,
            )
            row_y += 28
            if step.state == "running" and step.total:
                done = min((step.done or 0) / step.total, 1.0)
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
                then = "Retried at the next start" if step.retry else "Not retried"
                self._text(then, text_x, row_y + 16, size=13, color=_MUTED)
                row_y += 42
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
        bar_x = box.left / self._scale - 20 - 160
        bar_y = box.centery / self._scale - 3
        self._rect(_LINE, bar_x, bar_y, 160, 6, radius=3)
        left = closing_s / hold_s if hold_s else 0.0
        if left:
            self._rect(_MUTED, bar_x, bar_y, 160 * left, 6, radius=3)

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


def _amount(step: Step) -> str:
    done, total = step.done or 0, step.total or 0
    if step.unit == "bytes":
        return f"{done / 1e9:.1f} / {total / 1e9:.1f} GB"
    return f"{done:.0f} / {total:.0f}"


def _clock(moment: datetime | None) -> str:
    return "–" if moment is None else moment.astimezone().strftime("%H:%M")


def _duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m {secs}s"
