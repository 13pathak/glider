""" "Show grid": numbered squares over the whole screen, for a spot that has
no name and no number of its own (a picture, a map, a canvas, a game).

Each of about 84 squares has its quarters lettered: "53B" puts the mouse in
one, on the control there when that is clear (snap.py), and "53B top left"
on one of nine points in it, about 25 pixels apart. For a smaller target the
number alone opens its square, magnified by the client, as a grid of 9 by 9,
and a second number puts the mouse within about 10 pixels of anywhere. No
model is needed. Which numbers are on screen, and what a number means, is numbers.py's.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt

SQUARES = 84  # about, on any screen: none of their numbers has three digits
FINE = 9  # along each side of a square that opened
# An opened square shows this much of its size beyond each edge: what the user
# aims at may lie on the line between two squares.
AROUND = 1 / 20

# The nine points of a part, in reading order.
SPOTS = ("top left", "top", "top right", "left", "middle", "right", "bottom left", "bottom", "bottom right")

Box = tuple[float, float, float, float]  # left, top, width, height in frame px


@dataclass(frozen=True)
class Grid:
    size: tuple[int, int]  # of the frame it was made for
    region: Box
    cols: int
    rows: int
    outer: Grid | None = None  # the grid whose square this is

    @property
    def cells(self) -> list[Box]:
        """The squares in reading order."""
        left, top, w, h = self.region
        cw, ch = w / self.cols, h / self.rows
        return [(left + c * cw, top + r * ch, cw, ch) for r in range(self.rows) for c in range(self.cols)]

    def open(self, cell: Box) -> Grid:
        """The finer grid in one of the squares."""
        x, y, w, h = cell
        left, top = max(0.0, x - w * AROUND), max(0.0, y - h * AROUND)
        right = min(float(self.size[0]), x + w * (1 + AROUND))
        bottom = min(float(self.size[1]), y + h * (1 + AROUND))
        return Grid(self.size, (left, top, right - left, bottom - top), FINE, FINE, self)


def quarter(cell: Box, i: int) -> Box:
    """A square's quarter: 0 to 3, in reading order."""
    x, y, w, h = cell
    return x + w / 2 * (i % 2), y + h / 2 * (i // 2), w / 2, h / 2


def spot(part: Box, name: str = "middle") -> tuple[int, int]:
    """One of a part's nine points: the middle of that ninth of it."""
    x, y, w, h = part
    down, right = divmod(SPOTS.index(name), 3)
    return int(x + w * (2 * right + 1) / 6), int(y + h * (2 * down + 1) / 6)


def whole(size: tuple[int, int]) -> Grid:
    """The first grid, over a frame of this size: squares, or nearly."""
    side = sqrt(size[0] * size[1] / SQUARES)
    cols, rows = (max(1, round(v / side)) for v in size)
    return Grid(size, (0.0, 0.0, float(size[0]), float(size[1])), cols, rows)
