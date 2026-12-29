"""Move the mouse by voice: "move cursor right", "a little to the left", "far
right", "to the centre", "200 pixels up".

On 23 Dec 2026 "move cursor to right" looked for a control named "right" for
5 s, three times, and moved nothing. A direction needs no model and nothing on
the screen, so it is understood here. Right after a move the direction alone
is enough: "a bit more", "left", "back", "too far".

"Click and drag down" is the same move with the button held. On 27 Dec 2026 it
was a click and then a bare move, and the scroll bar stayed where it was."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .numbers import value

# Parts of the display's width, so a step looks the same up and across.
STEP, LITTLE, LOT = 1 / 8, 1 / 40, 1 / 3
FINE = 1 / 6  # of these, after a grid: "a little left" is 8 pixels, not 48
# "Far right" stays this far from the edge: beside a scroll bar, not on it.
# Said again from there, it goes to the edge itself.
MARGIN = 1 / 64
NEAR = 4
MAX_STEPS = 10

_POLITE = re.compile(r"^(?:(?:please|glider|hey|now|ok|okay|and|just|can you|could you) )+|(?: (?:please|now))+$")
_VERB = r"(?:move|put|bring|take|shift|push|nudge|slide|send|get|place|drag)"
_NOUN = r"(?:the |my |your )?(?:mouse ?)?(?:curs[eo]r'?s?|pointer|mouse|mouse arrow)"
_NAMED = re.compile(rf"(?:{_VERB} )?{_NOUN}(?: {_VERB})? (?P<rest>.+)")
_BARE = re.compile(rf"(?:{_VERB} )?(?:it )?(?P<rest>.+)")

# "Write": how speech recognition may hear "right".
_X = {"left": -1, "leftwards": -1, "leftward": -1, "right": 1, "rightwards": 1, "rightward": 1, "write": 1}
_Y = {"up": -1, "upwards": -1, "upward": -1, "down": 1, "downwards": 1, "downward": 1}
_ENDS = {"top": -1, "upper": -1, "bottom": 1, "lower": 1}
_LITTLE = frozenset("little bit slightly tiny smidge touch tad".split())
_LOT = frozenset(("lot", "much"))
_FAR = frozenset("far edge side corner end extreme".split())
_CENTER = frozenset(("center", "centre", "middle"))
_MORE = frozenset(("more", "further", "farther", "again"))
_FILL = frozenset("to the a an of by and just some in on at towards toward hand very it".split())
_UNITS = frozenset(("pixel", "pixels", "px"))
_TIMES = frozenset(("time", "times", "step", "steps"))
_ALL_THE_WAY = re.compile(r"\b(?:all (?:the )?way|as far as (?:possible|you can|it goes))\b")
_OF_SCREEN = re.compile(r"\b(?:of|on) (?:the |my |this )?(?:screen|display|monitor|page)\b")
_TOO_FAR = re.compile(r"(?:(?:that's|that is|it's) )?(?:a bit )?too (?:far|much)")


@dataclass(frozen=True)
class Ask:
    dx: int = 0  # -1 left, 1 right
    dy: int = 0  # -1 up, 1 down
    size: str = "step"  # step | little | lot | far | half | px
    n: int = 1  # how many of them, or pixels
    center: bool = False  # to the middle, but for a side that is named
    fine: bool = False  # goes on from a spot picked on a grid: smaller steps
    drag: bool = False  # with the left button held

    @property
    def line(self) -> str:
        side = " ".join(w for w in ({-1: "up", 1: "down"}.get(self.dy), {-1: "left", 1: "right"}.get(self.dx)) if w)
        words = [
            "drag" if self.drag else "cursor",
            "far" if self.size == "far" and side else "",
            "center" if self.center else "",
            side,
            {"little": "a little", "lot": "a lot", "px": f"{self.n} pixels"}.get(self.size, ""),
        ]
        return " ".join(w for w in words if w)


def _clean(text: str) -> str:
    t = " ".join(re.sub(r"[.!?,:;\"“”@-]+", " ", text.casefold().replace("’", "'")).split())
    return _POLITE.sub("", t)


def _where(rest: str, last: Ask | None = None) -> Ask | None:
    """The move `rest` says, or None when any word of it is about something
    else ("to the right of the search box")."""
    rest = _ALL_THE_WAY.sub("far", rest)
    rest, of_screen = _OF_SCREEN.subn("", rest)
    dx = dy = 0
    size, center, more, back, other = "", False, False, False, []
    for w in rest.split():
        if w in _X:
            dx = _X[w]
        elif w in _Y:
            dy = _Y[w]
        elif w in _ENDS:
            dy, size = _ENDS[w], size or "far"
        elif w in _LITTLE:
            size = "little"
        elif w in _LOT:
            size = "lot"
        elif w in _FAR:
            size = size or "far"
        elif w in _CENTER:
            center = True
        elif w in _MORE:
            more = True
        elif w == "back":
            back = True
        elif w in _UNITS:
            size = "px"
        elif w in _TIMES:
            size = size or "step"
        elif w not in _FILL:
            other.append(w)
    n = 1
    if other:  # a number, or words about something else
        text = " ".join(other)
        n = int(text) if re.fullmatch(r"\d{4}", text) else value(text) or 0
        if not size and n > MAX_STEPS:
            size = "px"  # "right 200"
        if n < 1 or not size or size != "px" and n > MAX_STEPS:
            return None
    elif size == "px":
        return None
    if center:
        return Ask(dx, dy, "far", center=True) if not (more or back or other) else None
    if dx or dy:
        # "To the right of the screen" is its side, not a step.
        return Ask(dx, dy, size or ("far" if of_screen else "step"), n)
    if last is None or last.center or of_screen:
        return None
    if back:
        return replace(
            last, dx=-last.dx, dy=-last.dy, size=size or last.size.replace("far", "step"), n=n if other else last.n
        )
    if (more or size in ("little", "lot")) and last.size != "far":
        return replace(last, size=size or last.size, n=n if other else 1 if size else last.n)
    return None


_BAR = r"(?:that|the|this) (?:scroll ?bar|scroller|slider|bar|handle)"
_DRAG = re.compile(
    r"(?:(?:uh|um|and|then|left|keep) )*"
    r"(?P<held>(?:left )?(?:click|press|hold)(?: (?:it|here|on it|down|left click|the (?:mouse|button)|and hold))* (?:and )?(?:then )?)?"
    rf"drag(?: it| {_BAR})? (?P<rest>.+?)(?: (?:on )?{_BAR})?"
)


def drag(text: str, last: Ask | None = None) -> Ask | None:
    """ "Click and drag down", from where the mouse is. "Drag it down" alone
    only right after a move: before that, "it" is something else."""
    t = _clean(text)
    m = _DRAG.fullmatch(t) if len(t) <= 80 and not _NAMED.fullmatch(t) else None
    ask = _where(m["rest"]) if m and (m["held"] or last is not None) else None
    # What is dragged is small, a scroll bar or a slider: small steps.
    return replace(ask, fine=True, drag=True) if ask else None


def command(text: str, last: Ask | None = None) -> Ask | None:
    """The move a whole utterance asks for. `last`: the move made moments ago,
    which "a bit more" and "left" go on from."""
    t = _clean(text)
    if len(t) > 80:
        return None
    if m := _NAMED.fullmatch(t):
        return _where(m["rest"], replace(last, drag=False) if last else None)
    if ask := drag(t, last):
        return ask
    if last is None or re.match(r"go\b", t):
        return None  # "go back", "go down": the page's
    if _TOO_FAR.fullmatch(t):
        return replace(last, dx=-last.dx, dy=-last.dy, size="half", n=1) if last.size != "far" else None
    ask = _where(m["rest"], last) if (m := _BARE.fullmatch(t)) else None
    return replace(ask, fine=last.fine) if ask else None


# After a pick on a grid: only a direction goes on from there.
PICKED = Ask(size="far", center=True, fine=True)


@dataclass(frozen=True)
class Click:
    """A click where the mouse is."""

    verb: str = "click"  # click | double | rightclick

    @property
    def line(self) -> str:
        return {"double": "double click", "rightclick": "right click"}.get(self.verb, self.verb) + " here"


_CLICK = re.compile(
    r"(?:(?P<how>left|right|double) ?)?(?:mouse ?)?(?:click|tap)(?: (?P<where>.+))?|press (?P<here>here)"
)
# "Click here", as speech recognition may write it in one word or another.
_RUN_ON = re.compile(r"clier|clicker|clicks here|clicked here")
_HERE = re.compile(
    r"(?:right |just )?(?:here|hear)|(?:at|on|with|where) (?:the |my )?(?:mouse ?)?(?:cursor|pointer|mouse)(?: is)?(?: now)?"
)
_IT = re.compile(r"(?:on )?(?:it|that|this|there)(?: one)?(?: now)?")


def click(text: str, moved: bool = False) -> Click | None:
    """ "Click here", in a whole utterance or a line of the model's. "Click"
    and "click it" mean that only when the mouse was `moved` moments ago: the
    first word of "click ... subscribe" can arrive alone."""
    m = _CLICK.fullmatch(_RUN_ON.sub("click here", _clean(text)))
    if not m:
        return None
    where = m["here"] or m["where"] or ""
    if not _HERE.fullmatch(where) and not (moved and (not where or _IT.fullmatch(where))):
        return None
    return Click({"double": "double", "right": "rightclick"}.get(m["how"] or "", "click"))


def line(text: str) -> Ask | None:
    """The model's line for it: `cursor right`, `cursor far left`, `cursor up a
    little`, `cursor right 200 pixels`, `cursor center`. Also a `move` whose
    target is only a side, `move @"far right"`. With the button held: `drag down`."""
    t = _clean(text)
    if t.startswith("drag ") and "@" not in text:
        return drag(t, PICKED)
    m = _NAMED.fullmatch(t) or re.fullmatch(r"move (?P<rest>.+)", t)
    return _where(m["rest"]) if m else None


def length(ask: Ask, wide: int) -> int:
    """How far one move goes, in pixels of a display this `wide`."""
    if ask.size == "px":
        return ask.n
    part = {"little": LITTLE, "lot": LOT}.get(ask.size, STEP) * (FINE if ask.fine else 1)
    return max(1, round(wide * part)) * ask.n


def target(ask: Ask, at: tuple[int, int], display: tuple[int, int, int, int], last_px: int = 0) -> tuple[int, int, int]:
    """Where the mouse goes from `at`, inside `display` (left, top, right,
    bottom), and how long the move is. `last_px`: how long the one was that
    went too far."""
    left, top, right, bottom = display
    px = max(1, last_px // 2) if ask.size == "half" else length(ask, right - left)
    edge = round((right - left) * MARGIN)
    x = min(max(at[0], left), right - 1)
    y = min(max(at[1], top), bottom - 1)
    if ask.center:
        x, y = (left + right) // 2, (top + bottom) // 2
    if ask.size == "far":
        was = x, y
        x = {-1: left + edge, 0: x, 1: right - 1 - edge}[ask.dx]
        y = {-1: top + edge, 0: y, 1: bottom - 1 - edge}[ask.dy]
        # A frame has fewer pixels than the screen: near is there.
        there = (x - was[0]) * ask.dx <= NEAR and (y - was[1]) * ask.dy <= NEAR
        if not ask.center and (ask.dx or ask.dy) and there:
            x = {-1: left, 0: x, 1: right - 1}[ask.dx]
            y = {-1: top, 0: y, 1: bottom - 1}[ask.dy]
    else:
        x, y = x + ask.dx * px, y + ask.dy * px
    return min(max(x, left), right - 1), min(max(y, top), bottom - 1), px
