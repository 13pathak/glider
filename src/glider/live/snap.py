"""What "click 53A" means on a grid: the control in that part of the screen,
or, when it could be more than one, which ones to ask about.

A part is about 80 by 77 pixels, so its middle often misses the button the
user sees in it. A control belongs to the part that holds most of it; on an
edge, to both sides when they hold about as much. "53A top left" never comes
here: it names a point.
"""

from __future__ import annotations

from .grid import Box
from .resolve import click_point, role_of

# As much of a control as the part that holds the most, for both to have it.
# On 945 controls of 19 real screens (26 Dec 2026) no part named for a control
# picked another one; with 0.9, 82 did for a part with the smaller piece.
ABOUT = 0.6
SOME = 0.25  # of a control: enough when nothing belongs to the part
BEHIND = 2.0  # parts wide and high: a tile or a page, with controls on it
PAGE = 0.25  # of the screen: a text page, not a control to choose


def _overlap(at: float, size: float, start: float, length: float) -> float:
    return max(0.0, min(at + size, start + length) - max(at, start))


def _belongs(at: float, size: float, start: float, length: float) -> bool:
    """Along one side: no other part holds clearly more of `at`..`at + size`."""
    first = int((at - start) // length)
    last = int((at + size - start) // length)
    most = max(_overlap(at, size, start + i * length, length) for i in range(first, last + 1))
    here = _overlap(at, size, start, length)
    return here > 0 and here >= ABOUT * most


def meant(rows: list[dict], part: Box, frame: tuple[int, int]) -> list[dict]:
    """The controls a part can mean: none (its middle is all there is to go
    by), one (it is sure), or several to ask about."""
    left, top, w, h = part
    mid = (left + w / 2, top + h / 2)

    def held(r: dict) -> float:
        return _overlap(r["x"], r["w"], left, w) * _overlap(r["y"], r["h"], top, h)

    def under_middle(r: dict) -> bool:
        return r["x"] <= mid[0] < r["x"] + r["w"] and r["y"] <= mid[1] < r["y"] + r["h"]

    rows = [r for r in rows if held(r) > 0]
    here = [r for r in rows if _belongs(r["x"], r["w"], left, w) and _belongs(r["y"], r["h"], top, h)]
    here = here or [r for r in rows if held(r) >= SOME * r["w"] * r["h"]]
    # The page a control is on is not a choice. A tile is, if the letter is on it.
    behind = [r for r in here if r["w"] >= BEHIND * w and r["h"] >= BEHIND * h]
    front = [r for r in here if r not in behind]
    if front:
        page = PAGE * frame[0] * frame[1]
        here = front + [r for r in behind if under_middle(r) and r["w"] * r["h"] < page]
    # A table's cell is mostly text: what else is there is meant.
    return [r for r in here if r.get("role") != "cell"] or here


def point(el: dict, part: Box, rows: list[dict]) -> tuple[int, int]:
    """Where to click `el` for that part: as anywhere else when the part has
    most of it, else in the middle of what the part has of it."""
    left, top, w, h = part
    x0, x1 = max(el["x"], left), min(el["x"] + el["w"], left + w)
    y0, y1 = max(el["y"], top), min(el["y"] + el["h"], top + h)
    if role_of(el) != "AXSlider" and (x1 - x0) * (y1 - y0) >= el["w"] * el["h"] / 2:
        return click_point(el, rows)
    return int((x0 + x1) / 2), int((y0 + y1) / 2)
