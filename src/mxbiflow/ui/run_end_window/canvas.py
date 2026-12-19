"""Draws shapes and text that scale with the window.

Positions and sizes are in the units of a 1024x600 window. The font is the bundled
DejaVu Sans (``ui/fonts/``, its licence alongside).
"""

from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import NamedTuple

import pygame

_FONTS = Path(__file__).parent.parent / "fonts"
_DESIGN_SIZE = (1024, 600)

type Color = tuple[int, int, int]


class TextBox(NamedTuple):
    """Where a text is."""

    left: float
    right: float
    center_y: float


class Canvas:
    """``width`` and ``height`` are those of ``surface`` in the canvas's units."""

    def __init__(self, surface: pygame.Surface) -> None:
        self._surface = surface
        width, height = surface.get_size()
        self._scale = min(width / _DESIGN_SIZE[0], height / _DESIGN_SIZE[1])
        self.width = round(width / self._scale)
        self.height = round(height / self._scale)

    def fill(self, color: Color) -> None:
        self._surface.fill(color)

    def text(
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
    ) -> TextBox:
        """Draw ``value`` with its top left (or top right) at x, y.

        A text wider than ``width`` is cut and ends with an ellipsis.
        """
        font = _font(self._pixels(size), bold)
        if width is not None:
            value = _fit(value, font, self._pixels(width))
        image = font.render(value, True, color)
        box = image.get_rect()
        corner = (self._pixels(x), self._pixels(y))
        if right:
            box.topright = corner
        else:
            box.topleft = corner
        self._surface.blit(image, box)
        return TextBox(
            left=box.left / self._scale,
            right=box.right / self._scale,
            center_y=box.centery / self._scale,
        )

    def rectangle(
        self,
        color: Color,
        x: float,
        y: float,
        width: float,
        height: float,
        *,
        radius: float,
    ) -> None:
        pygame.draw.rect(
            self._surface,
            color,
            self._box(x, y, width, height),
            border_radius=self._pixels(radius),
        )

    def circle(
        self, color: Color, x: float, y: float, radius: float, *, stroke: float = 0
    ) -> None:
        """A filled circle, or a ring with a ``stroke``."""
        pygame.draw.circle(
            self._surface,
            color,
            (self._pixels(x), self._pixels(y)),
            self._pixels(radius),
            max(self._pixels(stroke), 1) if stroke else 0,
        )

    def line(
        self, color: Color, points: Sequence[tuple[float, float]], *, stroke: float = 0
    ) -> None:
        """A line through ``points``, one pixel thin without a ``stroke``."""
        pygame.draw.lines(
            self._surface,
            color,
            False,
            [(self._pixels(x), self._pixels(y)) for x, y in points],
            max(self._pixels(stroke), 1),
        )

    def button(
        self,
        label: str,
        x: float,
        y: float,
        width: float,
        height: float,
        *,
        color: Color,
        label_color: Color,
    ) -> None:
        box = self._box(x, y, width, height)
        pygame.draw.rect(self._surface, color, box, border_radius=self._pixels(8))
        image = _font(self._pixels(18), True).render(label, True, label_color)
        self._surface.blit(image, image.get_rect(center=box.center))

    def contains(
        self,
        position: tuple[int, int],
        x: float,
        y: float,
        width: float,
        height: float,
    ) -> bool:
        """Whether ``position``, in pixels of the window, is in this rectangle."""
        return self._box(x, y, width, height).collidepoint(position)

    def _pixels(self, value: float) -> int:
        return round(value * self._scale)

    def _box(self, x: float, y: float, width: float, height: float) -> pygame.Rect:
        return pygame.Rect([self._pixels(value) for value in (x, y, width, height)])


@cache
def _font(size: int, bold: bool) -> pygame.font.Font:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return pygame.font.Font(_FONTS / name, size)


def _fit(value: str, font: pygame.font.Font, width: int) -> str:
    """Cut ``value`` with an ellipsis so it renders within ``width`` pixels."""
    if font.size(value)[0] <= width:
        return value
    while value and font.size(value + "…")[0] > width:
        value = value[:-1]
    return value.rstrip() + "…"
