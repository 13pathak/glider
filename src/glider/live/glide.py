""" "Keep scrolling": said once, the page moves until "stop". "Mouse scroll":
the mouse, below or above the middle of the page, moves it.

On 24 Dec 2026, 20 of the user's 27 scrolls were the same one again, up to
five in 27 s. An article glides at a pace to read by; a feed stops at each
post, longer for a long one. "Faster", "slower", "wait", "go on", "up".

The wheel is turned from here, a few units at a time: the client's `scroll`
moves the mouse first and goes by whole lines, which hops. So what the client
does for its own input is done here too: a key, a click, the mouse in the
user's hand or another window in front ends the motion, and Esc twice ends it
through Session.stop. Posts go through the client, like any scroll.
"""

from __future__ import annotations

import asyncio
import re
import sys
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from ..audio.utterance import is_stop
from .scroll import Scroller, View, column, moved

TICK_S = 0.05
# Wheel units a second (120 are one notch, about 100 px of a web page): a
# screen takes about 45 s. Each "faster" is this many times as fast.
PACE, FASTER = 24.0, 1.6
SLOWEST, FASTEST = -3, 9
CHUNK = 4  # units sent at once: fewer are lost in some apps
# A post stays this long, and longer for each part of the screen it fills.
POST_S, SCREEN_S = 1.5, 7.0
LOOK_S = 3.0  # between two looks at whether the page still moves
STILL = 3  # looks in a row without a move: the end
END_TRIES, END_WAIT_S = 3, 1.5  # a feed may be loading its next posts
TOUCH_PX = 12  # the mouse moved further than this: the user has it
PAUSED_S = 300.0
LONGEST_S = 1200.0
# "Mouse scroll": the middle that rests, how far out it is fastest (parts of
# the way to the page's edge: beyond it are the browser's own bars, which take
# the wheel for themselves), and that speed.
REST, FULL, MOUSE_TOP = 0.1, 0.85, 1500.0


# ------------------------------------------------------------------ words
@dataclass(frozen=True)
class Ask:
    kind: str  # on | mouse | stop | wait | go | pace | way
    way: str = ""  # down | up | turn
    pace: int = 0


_POLITE = re.compile(
    r"^(?:(?:please|glider|hey|now|ok|okay|and|just|can you|could you) )+|(?: (?:please|now|for me|a bit|a little))+$"
)
_WAY = r"(?: the page| it)?(?: (?P<way>up|down|upwards?|downwards?))?"
_HOW = r"(?: (?P<how>slowly|slow|fast|quickly))?"
_UNTIL = r"(?: (?:until|till) i (?:say|tell you)(?: to)? stop)?"
_ON = re.compile(
    rf"(?:(?:keep(?: on)?|continue|start|carry on|don't stop) scrolling|auto(?:matic(?:ally)?)?[ -]?scroll(?:ing)?){_WAY}{_HOW}{_UNTIL}"
)
_ON_HOW = re.compile(
    rf"scroll{_WAY} (?P<how>slowly|continuously|continually|non ?stop|automatically|by itself|on its own|(?:until|till) i (?:say|tell you)(?: to)? stop)"
)
_MOUSE = re.compile(
    r"(?:(?:start|turn on|use) )?(?:the )?mouse[ -]?(?:sc)?roll(?:ing)?(?: mode)?(?: on)?"
    r"|scroll (?:with|by|using) (?:the |my )?mouse|use (?:the |my )?mouse to scroll"
)
_STOP = re.compile(
    r"(?:stop|end|quit)(?: (?:scrolling|the scrolling|auto ?scroll|mouse scroll(?:ing)?|it|there|here|right there|moving))"
    r"|(?:that's |that is )?enough|(?:turn off (?:the )?)?mouse scroll(?:ing)?(?: off)|turn off (?:the )?mouse scroll(?:ing)?"
)
_WAIT = re.compile(
    r"wait(?: (?:here|there|a (?:second|sec|moment|minute|bit)))?|pause(?: (?:here|there|it|scrolling|the scrolling))?"
    r"|hold (?:on|it)(?: a (?:second|sec|moment|minute))?|one (?:moment|second)"
)
_GO = re.compile(
    r"(?:go|carry|move) on|continue|resume(?: scrolling)?|(?:keep|start) going(?: (?P<way>up|down))?|go ahead"
)
# "Fester" and "floor": what the speech model on the PC writes for these.
_FASTER = re.compile(
    r"(?:(?:go|scroll|move|a bit|a little|bit|even|much) )*(?:faster|fester|foster|fasta|fosta)|speed (?:it )?up|(?:that's |it's )?too slow"
)
_SLOWER = re.compile(
    r"(?:(?:go|scroll|move|a bit|a little|bit|even|much) )*(?:slower|slow|floor)|slow (?:it )?down|(?:that's |it's )?too fast"
)
_TURN = re.compile(r"(?:(?:go|move) )?(?:back )?(?P<way>up|down)(?:wards?)?|(?:the )?other way|reverse")


def command(text: str, on: bool = False, lately: bool = False) -> Ask | None:
    """What a whole utterance asks of it. `on`: it runs or waits, so "faster"
    and "stop" are about it. `lately`: the page scrolled moments ago, which
    "keep going" goes on with."""
    t = " ".join(re.sub(r"[.!?,]+", " ", text.casefold().replace("’", "'")).split())
    if not t or len(t) > 70:
        return None
    if on and is_stop(t):
        return Ask("stop")
    t = _POLITE.sub("", t)
    if m := _ON.fullmatch(t) or _ON_HOW.fullmatch(t):
        pace = {"slowly": -1, "slow": -1, "fast": 2, "quickly": 2}.get(m["how"] or "", 0)
        return Ask("on", (m["way"] or "").removesuffix("s").removesuffix("ward"), pace)
    if _MOUSE.fullmatch(t):
        return Ask("mouse")
    if on and _STOP.fullmatch(t):
        return Ask("stop")
    if on and _WAIT.fullmatch(t):
        return Ask("wait")
    if (on or lately) and (m := _GO.fullmatch(t)):
        # "Go on" and "continue" alone mean many things: only while it waits.
        if on or "keep going" in t:
            return Ask("go", m["way"] or "")
    if on:
        much = 2 if "much" in t else 1
        if _FASTER.fullmatch(t):
            return Ask("pace", pace=much)
        if _SLOWER.fullmatch(t):
            return Ask("pace", pace=-much)
        if m := _TURN.fullmatch(t):
            return Ask("way", m["way"] or "turn")
    return None


_LINES = {
    "scroll faster": Ask("pace", pace=1),
    "scroll slower": Ask("pace", pace=-1),
    "pause scrolling": Ask("wait"),
    "resume scrolling": Ask("go"),
    "stop scrolling": Ask("stop"),
}


def line(text: str) -> Ask | None:
    """A line of the model's: `keep scrolling down`, `mouse scroll`,
    `scroll faster`, `pause scrolling`, `stop scrolling`."""
    t = " ".join(text.strip().strip(".").casefold().split())
    return _LINES.get(t) or command(t)


# ------------------------------------------------------------------ the wheel
class Hand:
    """The wheel, and what the user's own hands do meanwhile. Windows only."""

    def __init__(self) -> None:
        import ctypes

        from ..act.windows import WindowsBackend

        self.backend = WindowsBackend()
        self.user32 = ctypes.WinDLL("user32")
        self.user32.GetForegroundWindow.restype = ctypes.c_void_p
        self.user32.GetAsyncKeyState.restype = ctypes.c_short

    def turn(self, units: int) -> None:
        """Where the mouse is, without moving it. Positive is down."""
        from ..act.windows import MOUSEEVENTF_WHEEL, _mouse_input

        self.backend._dispatch([_mouse_input(MOUSEEVENTF_WHEEL, data=-units)])

    def pressed(self) -> frozenset[int]:
        """The mouse buttons and keys that are down, or were since the last
        look: a tap on a touchpad is shorter than a tick. Not Shift, Ctrl, Alt or Windows
        alone: those may be Glider's own hotkey."""
        skip = {0x10, 0x11, 0x12, 0x5B, 0x5C, *range(0xA0, 0xA6)}
        down = self.user32.GetAsyncKeyState
        return frozenset(vk for vk in range(1, 0xFF) if vk not in skip and down(vk) & 0x8001)

    def window(self) -> int | None:
        return self.user32.GetForegroundWindow()


def hand() -> Hand | None:
    return Hand() if sys.platform == "win32" else None


# ------------------------------------------------------------------ the motion
def speed(pace: int) -> float:
    return PACE * FASTER**pace


def stay(v: View, pace: int) -> float:
    """How long the post at the top is left there, in seconds."""
    seen = next((min(y + h, v.bottom) - max(y, v.top) for y, h in v.posts if y + h > v.top + 60), v.height)
    return (POST_S + SCREEN_S * min(1.0, seen / v.height)) / FASTER**pace


def mouse_speed(y: float, middle: float, reach: float, pace: int = 0) -> float:
    """Units a second for a mouse at `y`; positive is down.
    `reach`: from the middle of the page to its edge."""
    out = (y - middle) / reach
    part = min(1.0, max(0.0, (abs(out) - REST) / (FULL - REST)))
    return (1 if out > 0 else -1) * MOUSE_TOP * part**1.7 * FASTER**pace


class Glide:
    """One motion, from "keep scrolling" to its end. `run` returns why it
    ended: "" when there is nothing to tell the user."""

    def __init__(
        self,
        hand,
        scroller: Scroller,
        *,
        at: Callable[[], tuple[int, int] | None],  # the mouse, in the screen's own pixels
        display: tuple[int, int, int, int],
        go_to: Callable[[View | None], Awaitable[str | None]],  # put the mouse on the page; what went wrong
        post: Callable[[str], Awaitable[str]],  # one scroll of a feed: ok | end | touched | an error
        free: Callable[[], bool],  # nothing else acts, and Glider may
        say: Callable[[str], Awaitable[None]],
        # Where the mouse is, in frame pixels, and whether that is known to
        # scroll by itself; None when it is the page that is to move.
        aside: Callable[[], tuple[int, int, bool] | None] = lambda: None,
        way: str = "down",
        pace: int = 0,
        mouse: bool = False,
    ):
        self.hand, self.scroller = hand, scroller
        self.at, self.display, self.go_to, self.post, self.free, self.say = at, display, go_to, post, free, say
        self.aside = aside
        self.way, self.pace, self.mouse = way, 0, mouse
        self.waits = False
        self.home: tuple[int, int] | None = None
        self.front = None
        self.held: frozenset[int] = frozenset()  # down since before it began
        self.at_end = False
        self.on_page = False  # what was under the mouse is the page after all
        self._left = 0.0  # units not sent yet
        self.faster(pace)

    # What the user says while it runs.
    def faster(self, by: int) -> None:
        self.pace = min(FASTEST, max(SLOWEST, self.pace + by))

    def turn(self, way: str) -> None:
        self.way = ("up" if self.way == "down" else "down") if way == "turn" else way
        self._left, self.at_end = 0.0, False

    def wait(self) -> None:
        self.waits = True

    def go(self) -> None:
        self.waits = False

    # What it does.
    def _settle(self) -> None:
        self.home, self.front, self.held = self.at(), self.hand.window(), self.hand.pressed()

    def _touched(self) -> bool:
        down = self.hand.pressed()
        new, self.held = down - self.held, self.held & down
        if new or self.hand.window() != self.front:
            return True
        now = self.at()
        if self.mouse or now is None or self.home is None:
            return False
        return max(abs(now[0] - self.home[0]), abs(now[1] - self.home[1])) > TOUCH_PX

    async def _pause(self) -> None:
        self.waits = True
        await self.say("Paused. Say “go on” or “stop”.")

    async def _tick(self) -> str | None:
        """A moment passes. None: go on. Else why it is over."""
        await asyncio.sleep(TICK_S)
        if not self.waits:
            if not self.free():
                return ""
            if self._touched():
                if self.mouse:
                    return "Mouse scroll is off"
                await self._pause()
        if self.waits:
            since = time.monotonic()
            while self.waits:
                if time.monotonic() - since > PAUSED_S:
                    return ""
                await asyncio.sleep(TICK_S)
            self._settle()
        return None

    def _turn(self, units: float) -> None:
        self._left += units
        n = int(self._left)
        if abs(n) >= CHUNK:
            self._left -= n
            self.hand.turn(n)

    async def run(self) -> str:
        start = time.monotonic()
        try:
            if self.mouse:
                return await self._by_mouse(start)
            why = None
            while why is None:
                if time.monotonic() - start > LONGEST_S:
                    return "Stopped scrolling: that was 20 minutes"
                if not self.on_page and (place := self.aside()) is not None:
                    why = await self._page(None, start, place)
                    continue
                v = await self.scroller.look()
                why = await (self._feed(start) if v is not None and v.posts else self._page(v, start))
            return why
        except OSError:
            return "Windows does not let Glider scroll this window"

    async def _feed(self, start: float) -> str | None:
        """Post after post, for as long as there are any."""
        ends = 0
        while time.monotonic() - start < LONGEST_S:
            status = await self.post(self.way)
            self._settle()  # that put the mouse on the page
            if status == "touched":
                await self._pause()
            elif status not in ("ok", "end"):
                return status
            ends = ends + 1 if status == "end" else 0
            if ends >= END_TRIES:
                return "That is the top" if self.way == "up" else "That is the end"
            v = await self.scroller.look()
            if v is None or not v.posts:
                return None  # another page
            done, way = 0.0, self.way
            while done < 1 and way == self.way:
                t0, waited = time.monotonic(), self.waits
                if (why := await self._tick()) is not None:
                    return why
                if not waited:
                    done += min(time.monotonic() - t0, 4 * TICK_S) / (END_WAIT_S if ends else stay(v, self.pace))
        return None

    async def _page(self, v: View | None, start: float, place: tuple[int, int, bool] | None = None) -> str | None:
        """`place`: turn the wheel right there, over a pop-up or a panel."""
        if place is None and (error := await self.go_to(v)):
            return error
        self._settle()
        self.at_end = False
        looks = asyncio.create_task(self._look_beside(place) if place else self._look_for_end())
        try:
            last = time.monotonic()
            while (now := time.monotonic()) - start < LONGEST_S:
                if self.at_end:
                    return "That is the top" if self.way == "up" else "That is the end"
                if place is not None and self.on_page:
                    return None
                # A computer that was busy for a second does not make up for it.
                self._turn((1 if self.way == "down" else -1) * speed(self.pace) * min(now - last, 4 * TICK_S))
                last, waited = now, self.waits
                if (why := await self._tick()) is not None:
                    return why
                if waited:
                    return None  # it may be another page by now
            return None
        finally:
            looks.cancel()

    async def _look_beside(self, place: tuple[int, int, bool]) -> None:
        """At its end a pop-up hands the wheel on to the page behind it. When
        the page moves from the start, there is no pop-up."""
        x, y, known = place
        before = await self.scroller.look(True)
        while before is not None and not before.left <= x < before.right:  # else the page's column is no witness
            await asyncio.sleep(LOOK_S)
            v = await self.scroller.look(True)
            if v is None or v.page != before.page:
                return
            went, _ = moved(column(before), column(v), 0)
            if went and known:
                self.at_end = True
            elif went:
                self.on_page = True
            elif went is not None:
                known, self.scroller.box = True, (v.page, x, y)
            if went:
                return
            before = v

    async def _look_for_end(self) -> None:
        """Only on a page seen to move: some never say where things are."""
        before, still, went, way = None, 0, False, self.way
        while True:
            waited = self.waits
            await asyncio.sleep(LOOK_S)
            v = await self.scroller.look(True)
            if v is None or before is None or waited or self.waits or way != self.way:
                before, still, way = v, 0, self.way
                continue
            shift, _ = moved(before, v, (1 if way == "down" else -1) * speed(self.pace) * LOOK_S)
            before = v
            went = went or bool(shift)
            still = still + 1 if shift == 0 else 0
            if went and still >= STILL:
                self.at_end = True

    async def _by_mouse(self, start: float) -> str:
        v, frame = await self.scroller.look(), self.scroller.frame()
        if error := await self.go_to(v):
            return error
        self._settle()
        middle = self.home[1] if self.home else (self.display[1] + self.display[3]) / 2
        left, top, right, bottom = self.display
        reach = (bottom - top) / 2 * (v.height / frame[1] if v is not None and frame else 1)
        last = time.monotonic()
        while (now := time.monotonic()) - start < LONGEST_S:
            here = self.at()
            rate = 0.0
            if here is not None and left <= here[0] < right and top <= here[1] < bottom:
                rate = mouse_speed(here[1], middle, reach, self.pace)
            if rate:
                self._turn(rate * min(now - last, 4 * TICK_S))
            else:
                self._left = 0.0
            last = now
            if (why := await self._tick()) is not None:
                return why
        return "Mouse scroll is off"
