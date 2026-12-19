"""What the run end window shows: a banner, the animals, the steps and the countdown."""

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ...infra.post_processing import AnimalSummary, SessionSummary, StageSummary
from ...infra.progress import StepProgress
from .canvas import Canvas, Color

_BACKGROUND = (17, 20, 24)
_CARD = (27, 31, 37)
_LINE = (45, 51, 60)
_TEXT = (232, 234, 237)
_MUTED = (140, 147, 158)
_FAINT = (88, 95, 106)
_GREEN = (74, 196, 128)
_RED = (238, 99, 89)
_AMBER = (240, 180, 70)

_MARGIN = 24
_PADDING = 20
_CARDS_TOP = 128
_CARDS_HEIGHT = 400
_CARDS_GAP = 20
_ANIMAL_HEIGHT = 64
_ABSENT_ANIMAL_HEIGHT = 52
_BAR_WIDTH = 160


class Button(Enum):
    STOP_COUNTDOWN = "Stop countdown"
    CLOSE = "Close"


class Countdown:
    """Runs for ``seconds`` from its creation, or never ends once it is stopped."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._ends_at: float | None = time.monotonic() + seconds

    def stop(self) -> None:
        self._ends_at = None

    @property
    def remaining_s(self) -> float | None:
        """``None`` once it is stopped."""
        return None if self._ends_at is None else self._ends_at - time.monotonic()

    @property
    def over(self) -> bool:
        remaining_s = self.remaining_s
        return remaining_s is not None and remaining_s <= 0


@dataclass(frozen=True)
class WindowContent:
    """What the window shows at one moment."""

    summary: SessionSummary
    steps: Sequence[StepProgress]
    """The steps after the run; without any, only the summary is shown."""
    countdown: Countdown | None = None
    """Until the window closes; ``None`` while the steps are done."""
    buttons: bool = False


@dataclass(frozen=True)
class _Area:
    """The place of a card."""

    x: float
    y: float
    width: float
    height: float

    @property
    def left(self) -> float:
        return self.x + _PADDING

    @property
    def right(self) -> float:
        return self.x + self.width - _PADDING

    @property
    def bottom(self) -> float:
        return self.y + self.height


def draw(canvas: Canvas, content: WindowContent) -> None:
    canvas.fill(_BACKGROUND)
    _draw_banner(canvas, content)
    _draw_cards(canvas, content)
    if content.countdown is None:
        return
    if content.buttons:
        _draw_buttons(canvas, content.countdown)
        _draw_countdown_left(canvas, content.countdown)
    else:
        _draw_countdown_right(canvas, content.countdown)


def button_at(
    canvas: Canvas, position: tuple[int, int], countdown: Countdown
) -> Button | None:
    """The button at ``position``, in pixels of the window."""
    for button, place in _button_places(canvas, countdown).items():
        if canvas.contains(position, *place):
            return button
    return None


# The banner


def _draw_banner(canvas: Canvas, content: WindowContent) -> None:
    summary = content.summary
    left, right = _MARGIN + _PADDING, canvas.width - _MARGIN - _PADDING
    canvas.rectangle(_CARD, _MARGIN, 24, canvas.width - 2 * _MARGIN, 84, radius=10)
    canvas.text(
        f"Session #{summary.session_id}",
        right,
        36,
        size=30,
        color=_TEXT,
        bold=True,
        right=True,
    )
    duration = canvas.text(
        f"  ·  {_duration(summary.duration_seconds)}",
        right,
        76,
        size=16,
        color=_MUTED,
        right=True,
    )
    times = canvas.text(
        f"{_clock(summary.started_at)} – {_clock(summary.ended_at)}",
        duration.left,
        74,
        size=18,
        color=_TEXT,
        bold=True,
        right=True,
    )
    color, heading, note = _outcome(content)
    room = times.left - left - 24
    canvas.text(heading, left, 36, size=30, color=color, bold=True, width=room)
    canvas.text(note, left, 76, size=16, color=_MUTED, width=room)


def _outcome(content: WindowContent) -> tuple[Color, str, str]:
    """The banner's color, heading and note."""
    steps = content.steps
    if content.countdown is None:
        if not steps:
            return _AMBER, "Finishing the run", "Keep the rig on"
        current = min(sum(step.state == "done" for step in steps) + 1, len(steps))
        note = f"Step {current} of {len(steps)}  ·  keep the rig on"
        return _AMBER, "Finishing the run", note
    failed = sum(step.state == "failed" for step in steps)
    if failed:
        return _RED, f"{failed} of {len(steps)} steps failed", "Details below"
    return _GREEN, "Run finished", "All steps done" if steps else ""


# The cards


def _draw_cards(canvas: Canvas, content: WindowContent) -> None:
    """The animals, and next to them the steps if there are any."""
    width = canvas.width - 2 * _MARGIN
    animals = content.summary.animals
    if not content.steps:
        _draw_animals(canvas, _Area(_MARGIN, _CARDS_TOP, width, _CARDS_HEIGHT), animals)
        return
    half = (width - _CARDS_GAP) / 2
    _draw_animals(canvas, _Area(_MARGIN, _CARDS_TOP, half, _CARDS_HEIGHT), animals)
    _draw_steps(
        canvas,
        _Area(_MARGIN + half + _CARDS_GAP, _CARDS_TOP, half, _CARDS_HEIGHT),
        content.steps,
    )


def _draw_card(canvas: Canvas, area: _Area, title: str) -> None:
    canvas.rectangle(_CARD, area.x, area.y, area.width, area.height, radius=10)
    canvas.text(title, area.left, area.y + 18, size=13, color=_MUTED, bold=True)


def _draw_animals(
    canvas: Canvas, area: _Area, animals: Sequence[AnimalSummary]
) -> None:
    _draw_card(canvas, area, "ANIMALS")
    name_x = area.left
    trials_x, correct_x, level_x = (
        area.x + area.width * share for share in (0.33, 0.51, 0.70)
    )
    for x, label in ((trials_x, "Trials"), (correct_x, "Correct"), (level_x, "Level")):
        canvas.text(label, x, area.y + 48, size=13, color=_FAINT)

    y = area.y + 76
    rows = int((area.bottom - y) // _ANIMAL_HEIGHT)
    shown = animals if len(animals) <= rows else animals[: rows - 1]
    for animal in shown:
        _draw_row_line(canvas, area, y)
        present = animal.trials > 0
        canvas.text(
            animal.name,
            name_x,
            y,
            size=20,
            color=_TEXT if present else _FAINT,
            bold=True,
            width=trials_x - name_x - 8,
        )
        if not present:
            canvas.text("did not come in", trials_x, y + 4, size=15, color=_FAINT)
            y += _ABSENT_ANIMAL_HEIGHT
            continue
        time_in_cage = f"{_duration(animal.duration_seconds)} in the cage"
        canvas.text(time_in_cage, name_x, y + 26, size=13, color=_MUTED)
        canvas.text(str(animal.trials), trials_x, y, size=20, color=_TEXT)
        accuracy = "–" if animal.accuracy is None else f"{animal.accuracy:.0%}"
        canvas.text(accuracy, correct_x, y, size=20, color=_TEXT)
        _draw_level(canvas, level_x, y, animal.stages, width=area.right - level_x)
        y += _ANIMAL_HEIGHT

    hidden = len(animals) - len(shown)
    if hidden:
        _draw_row_line(canvas, area, y)
        canvas.text(f"and {hidden} more", name_x, y, size=15, color=_MUTED)


def _draw_level(
    canvas: Canvas,
    x: float,
    y: float,
    stages: Sequence[StageSummary],
    *,
    width: float,
) -> None:
    """The level in the last of an animal's ``stages``, with the stage below it."""
    if not stages:
        return
    stage = stages[-1]
    changed = stage.initial_level != stage.final_level
    if stage.final_level is None:
        level = "–"
    elif changed:
        level = f"{stage.initial_level} → {stage.final_level}"
    else:
        level = str(stage.final_level)
    canvas.text(level, x, y, size=20, color=_GREEN if changed else _TEXT, bold=True)
    more = f" +{len(stages) - 1}" if len(stages) > 1 else ""
    canvas.text(stage.name + more, x, y + 26, size=13, color=_MUTED, width=width)


def _draw_row_line(canvas: Canvas, area: _Area, y: float) -> None:
    canvas.line(_LINE, [(area.left, y - 8), (area.right, y - 8)])


def _draw_steps(canvas: Canvas, area: _Area, steps: Sequence[StepProgress]) -> None:
    _draw_card(canvas, area, "AFTER THE RUN")
    x = area.x + 54
    width = area.right - x
    y = area.y + 52
    for step in steps:
        _draw_icon(canvas, step.state, area.x + 32, y + 11)
        canvas.text(
            step.step.label,
            x,
            y,
            size=17,
            color=_FAINT if step.state == "waiting" else _TEXT,
            bold=step.state == "running",
            width=width,
        )
        y += 28
        if step.state == "running" and step.total:
            share = min(step.done / step.total, 1.0)
            _draw_bar(canvas, x, y + 2, width - 110, 8, share=share, color=_AMBER)
            canvas.text(
                _amount(step), area.right, y - 3, size=14, color=_MUTED, right=True
            )
            y += 22
        if step.state == "failed":
            reason = step.reason or "failed"
            canvas.text(reason, x, y - 4, size=14, color=_RED, width=width)
            y += 22
        y += 8


def _draw_icon(canvas: Canvas, state: str, x: float, y: float) -> None:
    match state:
        case "done":
            canvas.circle(_GREEN, x, y, 10)
            tick = [(x - 5, y), (x - 1, y + 4), (x + 5, y - 4)]
            canvas.line(_BACKGROUND, tick, stroke=3)
        case "failed":
            canvas.circle(_RED, x, y, 10)
            canvas.line(_BACKGROUND, [(x - 4, y - 4), (x + 4, y + 4)], stroke=3)
            canvas.line(_BACKGROUND, [(x - 4, y + 4), (x + 4, y - 4)], stroke=3)
        case "running":
            canvas.circle(_AMBER, x, y, 10, stroke=3)
            canvas.circle(_AMBER, x, y, 4)
        case _:
            canvas.circle(_FAINT, x, y, 10, stroke=2)


def _draw_bar(
    canvas: Canvas,
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    share: float,
    color: Color,
) -> None:
    """A bar of which ``share`` is filled."""
    canvas.rectangle(_LINE, x, y, width, height, radius=height / 2)
    if share:
        canvas.rectangle(color, x, y, width * share, height, radius=height / 2)


# The countdown and the buttons


def _button_places(
    canvas: Canvas, countdown: Countdown
) -> dict[Button, tuple[float, float, float, float]]:
    """x, y, width and height of each button; a stopped countdown has only one."""
    x, y, height = canvas.width - _MARGIN - 140, canvas.height - 62, 48
    places: dict[Button, tuple[float, float, float, float]] = {
        Button.CLOSE: (x, y, 140, height)
    }
    if countdown.remaining_s is not None:
        places[Button.STOP_COUNTDOWN] = (x - 16 - 190, y, 190, height)
    return places


def _draw_buttons(canvas: Canvas, countdown: Countdown) -> None:
    for button, place in _button_places(canvas, countdown).items():
        primary = button is Button.CLOSE
        canvas.button(
            button.value,
            *place,
            color=_TEXT if primary else _LINE,
            label_color=_BACKGROUND if primary else _TEXT,
        )


def _draw_countdown_left(canvas: Canvas, countdown: Countdown) -> None:
    """Where the buttons leave room."""
    y = canvas.height - 49
    remaining_s = countdown.remaining_s
    if remaining_s is None:
        canvas.text(
            "Stays open until closed", _MARGIN, y, size=20, color=_MUTED, bold=True
        )
        return
    text = canvas.text(
        _closing_in(remaining_s), _MARGIN, y, size=20, color=_TEXT, bold=True
    )
    _draw_countdown_bar(
        canvas, text.right + 20, text.center_y, remaining_s / countdown.seconds
    )


def _draw_countdown_right(canvas: Canvas, countdown: Countdown) -> None:
    remaining_s = countdown.remaining_s
    if remaining_s is None:
        return
    text = canvas.text(
        _closing_in(remaining_s),
        canvas.width - _MARGIN,
        canvas.height - 44,
        size=20,
        color=_TEXT,
        bold=True,
        right=True,
    )
    _draw_countdown_bar(
        canvas,
        text.left - 20 - _BAR_WIDTH,
        text.center_y,
        remaining_s / countdown.seconds,
    )


def _draw_countdown_bar(
    canvas: Canvas, x: float, center_y: float, share: float
) -> None:
    _draw_bar(canvas, x, center_y - 3, _BAR_WIDTH, 6, share=share, color=_MUTED)


# Texts


def _closing_in(seconds: float) -> str:
    return f"Closing in {round(seconds)} s"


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
