"""Scroll by what is on the page, not by a fixed distance.

A feed (posts the page marks as articles, or tall list items): "scroll down"
puts the next post at the top, whole; a post taller than the screen is read to
its end first. Any other page: nearly a screen, so the last lines stay in
sight. Half a screen, the old step, cut a post at the top 41 times in 46 on
two feeds (22 Dec 2026).

The client says where posts are (`ax.query` `clickable` with `areas`). How far
one wheel line moves differs per computer and site, and headers that stay at
the top cover what is under them: both are measured on each scroll, by where
the page's own controls went, and put right.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter
from dataclasses import dataclass, replace
from typing import Awaitable, Callable

from .numbers import WORDS

LINE_PX = 40  # the client's `scroll` moves one wheel line for this many pixels
MIN_POST = 0.12  # of the page's height: a lower item is a row, not a post
SLACK = 24  # a post this near the top is at the top
HEADER_GAP = 40  # between the rows of a header, and above its first one
KEEP = 0.12  # of the page stays in sight when a whole screen is scrolled
MAX_COUNT = 10
LITTLE = 0.22  # of the page
HEADER_SURE = 2
SETTLE_S = 0.09  # between two looks at a page that moves
# And at most this long in all. A browser in view says where things are up to
# 1.3 s late (the user's own, 22 Dec 2026): only after this has nothing moved.
SETTLE_MAX_S = 1.9
STILL_S = 0.6
# A pop-up or a side panel under the mouse does not say how high it is. This
# leaves a line in sight in one of 240 pixels (a browser moves 200 for it).
BOX_PX, BOX_LITTLE_PX, BOX_FAR_PX = 240, 80, 4000
BOX_LOOK_S = 1.4  # at most, for the page beside it to say that it moved
BOX_SETTLE_S = 0.25  # between two of those looks: each reads all its controls
SAME_PLACE = 12  # the mouse did not leave a place this near


# ------------------------------------------------------------------ words
@dataclass(frozen=True)
class Ask:
    way: str  # down | up | top | end
    count: int = 1
    little: bool = False
    page: bool = False  # "scroll the page": not what is under the mouse


_POLITE = r"(?:(?:please|just|glider|now|ok|okay|and|can you|could you) )*"
_N = r"(?P<n>\d{1,2}|a|one|two|three|four|five|six|seven|eight|nine|ten|couple of|a couple of)"
_THING = r"(?:posts?|tweets?|articles?|stor(?:y|ies)|videos?|items?|ones?|times?|pages?|screens?|more)"
_LITTLE = r"(?:(?:just )?a (?:little|tiny|bit)(?: bit)?(?: more)?|slightly|a smidge)"
_PAGE = r"the (?:main |whole )?(?:page|article)"
_SCROLL = re.compile(
    rf"{_POLITE}(?:s[ct]roll|go|move|page)(?: (?P<page>{_PAGE})| it)? ?(?P<way>down|up|further|on)?"
    rf"(?: (?:on )?(?P<page2>{_PAGE}))?"
    rf"(?: (?P<little>{_LITTLE}))?(?: (?:by )?{_N}(?: {_THING})?)?(?: (?P<little2>{_LITTLE}))?"
    r"(?: to (?:the )?(?P<to>next|previous|last) (?:post|tweet|article|story|video|item|one))?(?: please| now| again)?"
)
_POST = re.compile(
    rf"{_POLITE}(?:(?:go|scroll|move|skip|jump|take me)(?: down| up| back)?(?: to)? )?(?:the )?"
    r"(?P<to>next|previous|prev|last) (?:(?P<n>\d|two|three|four|five) )?"
    r"(?:post|tweet|article|story|video|item)s?(?: please| now)?"
)
_FAR = re.compile(
    rf"{_POLITE}(?:scroll|go|jump|take me)(?: back)?(?: all the way)?(?: up| down)?(?: to)? (?:the )?(?:very )?"
    r"(?P<to>top|bottom|end)(?P<page> of (?:the )?(?:page|feed))?(?: please)?"
)
_AGAIN = re.compile(
    rf"{_POLITE}(?:next(?: one)?|again|once more|one more|more|further|(?:scroll|go) (?:more|further|again)"
    rf"|(?P<way>up|down)|(?P<little>{_LITTLE}))(?: please)?"
)
_LITTLE_FIRST = re.compile(rf"{_POLITE}(?P<scroll>scroll )?{_LITTLE} (?P<way>up|down)(?: please)?")
_MORE = re.compile(
    rf"({_POLITE}(?:scroll|go) (?:up|down)) (?:once more|one more|some more|more|again|further)(?: please)?"
)


def _count(word: str | None) -> int:
    if not word:
        return 1
    if word.isdigit():
        return max(1, min(int(word), MAX_COUNT))
    return 2 if "couple" in word else WORDS.get(word, 1)


def command(text: str, last: str | None = None) -> Ask | None:
    """The scroll a whole utterance asks for, else None: "scroll down and open
    the first one" is the model's. `last`: the way of a scroll moments ago,
    which "next" and "again" continue."""
    t = " ".join(re.sub(r"[.!?,]+", " ", text.casefold()).split())
    if len(t) > 70:
        return None
    if m := _MORE.fullmatch(t):
        t = m[1]
    if m := _FAR.fullmatch(t):
        return Ask("top" if m["to"] == "top" else "end", page=bool(m["page"]))
    if m := _POST.fullmatch(t):
        return Ask("down" if m["to"] == "next" else "up", _count(m["n"]))
    if (m := _SCROLL.fullmatch(t)) and (t.split()[-1] == "scroll" or m["way"] or m["to"] or "scroll" in t):
        if m["way"] == "on" and "scroll" not in t:
            return None  # "go on"
        up = m["way"] == "up" or m["to"] in ("previous", "last")
        page = bool(m["page"] or m["page2"])
        return Ask("up" if up else "down", _count(m["n"]), bool(m["little"] or m["little2"]), page)
    if (m := _LITTLE_FIRST.fullmatch(t)) and (m["scroll"] or last):
        return Ask(m["way"], little=True)  # "scroll just a little bit down"
    if last in ("down", "up") and (m := _AGAIN.fullmatch(t)):
        return Ask(m["way"] or last, 1, bool(m["little"]))
    return None


# ------------------------------------------------------------------ the page
@dataclass
class View:
    """One look at the page."""

    rows: list[dict]
    x: int
    top: int
    bottom: int
    posts: list[tuple[int, int]]  # (top, height), from the top down
    left: int = 0  # the column that is read: the posts', else most of the page
    right: int = 0
    page: str = ""  # its title, without the count of news in front

    @property
    def height(self) -> int:
        return self.bottom - self.top


def _list_of_posts(rows: list[dict], top: int, bottom: int) -> list[dict]:
    """List items that are a feed: tall, one right under the other, and most
    of what shows. A long list in an article is not."""
    rows = sorted(rows, key=lambda r: (r["y"], r["x"]))
    chain = [
        (a, b)
        for a, b in zip(rows, rows[1:])
        if a["x"] == b["x"] and -8 <= b["y"] - (a["y"] + a["h"]) <= 0.08 * (bottom - top)
    ]
    if len(chain) < 2:
        return []
    rows = [a for a, _ in chain] + [chain[-1][1]]
    shown = sum(max(0, min(r["y"] + r["h"], bottom) - max(r["y"], top)) for r in rows)
    tall = sorted(r["h"] for r in rows)[len(rows) // 2] >= 0.18 * (bottom - top)
    return rows if tall and shown >= 0.6 * (bottom - top) else []


def view(rows: list[dict], frame: tuple[int, int]) -> View | None:
    """None when no web page or document shows."""
    docs = [r for r in rows if r["role"] == "document" and r["w"] > 0 and r["h"] > 0]
    if not docs:
        return None
    d = max(docs, key=lambda r: r["w"] * r["h"])
    top, bottom = max(d["y"], 0), min(d["y"] + d["h"], frame[1])
    if bottom - top < 200:
        return None
    small = MIN_POST * (bottom - top)
    items = [r for r in rows if r["role"] in ("article", "row") and r["h"] >= small and r["w"] >= 0.15 * d["w"]]
    items = [r for r in items if d["x"] <= r["x"] + r["w"] / 2 < d["x"] + d["w"]]
    items = [r for r in items if r["role"] == "article"] or _list_of_posts(items, top, bottom)
    # A page often has several columns of cards: the feed is the one with the
    # most of them on and under the screen.
    columns = Counter(round(r["x"] / 40) for r in items)
    if columns:
        near = lambda r: abs(round(r["x"] / 40) - columns.most_common(1)[0][0]) <= 1  # noqa: E731
        items = [r for r in items if near(r)]
    posts = sorted({(r["y"], r["h"]) for r in items})
    if len(posts) < 2:
        posts = []  # one article is a page to read
    if posts:
        left, right = min(r["x"] for r in items), max(r["x"] + r["w"] for r in items)
    else:
        left, right = d["x"] + d["w"] // 4, d["x"] + 3 * d["w"] // 4
    return View(
        rows,
        (left + right) // 2,
        top,
        bottom,
        posts,
        left,
        right,
        re.sub(r"[^\w ]*\d+[^\w ]*", "", d.get("title") or "").strip(),
    )


def _named(rows: list[dict]) -> dict[tuple, list[tuple[int, int]]]:
    out: dict[tuple, list[tuple[int, int]]] = {}
    for r in rows:
        name = r.get("title") or r.get("label")
        if name and r["role"] not in ("document", "article", "row"):
            out.setdefault((r["role"], name, r["x"], r["w"]), []).append((r["y"], r["h"]))
    return out


def _by_controls(shifts: Counter, stayed: int, expected: float) -> int | None:
    real = Counter({d: n for d, n in shifts.items() if abs(d) > 1})
    if not real:
        return 0 if shifts else None
    shift, votes = real.most_common(1)[0]
    as_thought = 0.6 < shift / expected < 1.7 if expected else False
    if votes < 2 and stayed > 3 * votes and not as_thought:
        return 0  # one thing changed place, the page did not
    return shift


def moved(before: View, after: View, expected: float = 0) -> tuple[int | None, int]:
    """(how far the page went down, None when nothing on it tells; the lower
    edge of the header that stays at its top and covers it)."""
    a, b = _named(before.rows), _named(after.rows)
    shifts: Counter = Counter()
    stayed = 0
    now_at = []  # (how far each control went, where it is now), in the column
    for k, was in a.items():
        now = b.get(k)
        if now is None or len(was) != 1 or len(now) != 1:
            continue
        (y0, h), (y1, _) = was[0], now[0]
        if not before.top - 5 <= y0 < before.bottom + 5:
            continue  # the browser's own bars
        shifts[y0 - y1] += 1
        stayed += abs(y0 - y1) <= 1
        if k[2] < before.right and k[2] + k[3] > before.left:  # a side bar covers nothing
            now_at.append((y0 - y1, y1, y1 + h))
    # Posts go together, and their word counts before any control's: a row of
    # tabs that slides up and then sticks also goes together (X's profiles).
    # In a feed of equal posts the next one's place fits nearly as many, so
    # near `expected` wins.
    posts = Counter(p0 - p1 for p0, h0 in before.posts for p1, h1 in after.posts if abs(h0 - h1) <= 1)
    near = lambda d: sum(n for o, n in posts.items() if abs(o - d) <= 1)  # noqa: E731
    shift = max(posts, key=lambda d: (near(d), -abs(d - expected)), default=None)
    if shift is None or near(shift) < 2:
        shift = _by_controls(shifts, stayed, expected)
    if not shift or abs(shift) <= 1:
        return shift and 0, before.top
    # A header is one block from the top down, of what did not go along: it
    # stayed, or went only until it reached the top.
    edge = before.top
    for went, y, end in sorted(now_at, key=lambda c: c[1]):
        if abs(went) < abs(shift) - 3 and y <= edge + HEADER_GAP and end <= before.top + 0.3 * before.height:
            edge = max(edge, end + 4)
    return shift, edge


def column(v: View) -> View:
    """Only what is in the column that is read: what lies beside it, or over
    its edge, may move without the page."""
    return replace(v, rows=[r for r in v.rows if v.left <= r["x"] + r["w"] / 2 < v.right])


class Scroller:
    """`read` lists the page: its posts, and its controls too when `full` (that
    takes longer). `send` turns the wheel at (x, y) for so many pixels, down
    is positive, and returns what went wrong, if anything."""

    def __init__(
        self,
        read: Callable[[bool], Awaitable[list[dict] | None]],
        send: Callable[[int, int, int], Awaitable[str | None]],
        frame: Callable[[], tuple[int, int] | None],
    ):
        self.read, self.send, self.frame = read, send, frame
        self.line = float(LINE_PX)  # what one wheel line moves here
        self.measured = False
        self.turned = 0  # wheel lines of the last scroll, down is positive
        # (page title, way) -> the height of the header there. Some show one
        # only on the way up.
        self.header: dict[tuple[str, int], int] = {}
        self._sure: dict[tuple[str, int], int] = {}  # and how often that was seen
        self._odd = 0.0  # a line that measured otherwise, until it does again
        # What was seen to scroll by itself: (page title, x, y of the mouse).
        self.box: tuple[str, int, int] | None = None
        self._box_turned: tuple[int, int, int] | None = None  # (x, y, pixels) of the last scroll, if that was it

    async def look(self, full: bool = False) -> View | None:
        frame = self.frame()
        rows = await self.read(full) if frame is not None else None
        return view(rows, frame) if rows else None

    def _top(self, v: View, way: int) -> int:
        """Where the page starts to be seen, under its header."""
        return v.top + min(self.header.get((v.page, way), 0), int(0.3 * v.height))

    async def _turn(self, v: View, way: int, lines: int) -> str | None:
        self.turned += way * lines
        return await self.send(v.x, (v.top + v.bottom) // 2, way * lines * LINE_PX)

    async def _wheel(
        self, v: View, way: int, px: float, *, up: bool, full: bool
    ) -> tuple[View | None, int, str | None]:
        """Move the page by about `px` toward `way`: (the page then, how far
        down it went, an error). Whole wheel lines: `up` rounds up."""
        n = px / self.line
        lines = max(1, int(n + 0.98) if up else int(n + 0.02))
        if error := await self._turn(v, way, lines):
            return None, 0, error
        # A browser glides there and tells places on the way: the page is still
        # once it went as far as the wheel turns it. Before that is known, or
        # when something else is in the way, once nothing changed for long.
        goal = way * lines * self.line
        after, edge, went, seen = None, v.top, None, None
        t0 = since = time.monotonic()
        while (now := time.monotonic()) - t0 < SETTLE_MAX_S:
            await asyncio.sleep(SETTLE_S)
            after = await self.look(full)
            if after is None:
                return None, 0, None
            went, edge = moved(v, after, goal)
            if went != seen:
                seen, since = went, now
            if self.measured and went and abs(went - goal) <= max(3, 0.015 * abs(goal)):
                break
            if not self.measured and went and now - since >= STILL_S:
                break
            if went is None and now - t0 > SETTLE_MAX_S / 3:
                break  # nothing here tells
        self._learn(v, way, went, lines)
        if full and went:
            self._headed(v, way, edge)
        return after, went or 0, None

    def _headed(self, v: View, way: int, edge: int) -> None:
        k, high = (v.page, way), max(0, edge - v.top)
        same = abs(self.header.get(k, -99) - high) <= 6
        self._sure[k] = self._sure.get(k, 0) + 1 if same else 1
        self.header[k] = high

    def _learn(self, v: View, way: int, went: int | None, lines: int) -> None:
        if not went or went * way < 0:
            return
        per = abs(went) / lines
        if self.measured:
            # Pictures that load move a page too, and at its end it goes less:
            # another length counts when it comes twice (a site zoomed in).
            near = lambda a, b: abs(a - b) < 0.12 * b  # noqa: E731
            if near(per, self.line) or near(per, self._odd):
                self.line, self._odd = per, 0.0
            else:
                self._odd = per
        elif 0.4 * self.line < per < 4 * self.line:
            self.line, self.measured = per, True

    async def move(self, ask: Ask) -> str | None:
        """Do it. None: no page to go by, scroll the old way. Else a status:
        "ok", "end" (nothing more that way) or "error: ..."."""
        way = 1 if ask.way == "down" else -1
        self.turned, self._box_turned = 0, None
        v = await self.look()
        if v is None:
            return None
        if ask.little or not v.posts:
            return await self._read_on(v, way, LITTLE if ask.little else (1 - KEEP) * ask.count)
        status = "ok"
        for i in range(ask.count):
            v, status = await self._post(v, way)
            if status != "ok" or v is None:
                # The second of three may be the last there is: that is done.
                return "ok" if status == "end" and i else status
        return status

    @property
    def can_go_back(self) -> bool:
        return bool(self.turned or self._box_turned)

    def knows(self, x: int, y: int) -> bool:
        """The mouse is still on what scrolled by itself."""
        return self.box is not None and max(abs(x - self.box[1]), abs(y - self.box[2])) <= SAME_PLACE

    async def under(self, ask: Ask, x: int, y: int, pointed: bool) -> str | None:
        """Scroll what is under the mouse at (x, y): a pop-up, a side panel, a
        list. `pointed`: the user put it there by voice. None: that is the
        page, scroll it as ever. Else a status, as from `move`; "end" when it
        has no more, and the page behind it is back where it was.

        Nothing says what is under the mouse. So the wheel turns there, and
        the page tells: when its own column went along, it was the page."""
        self.turned, self._box_turned = 0, None
        far = ask.way in ("top", "end")
        v = await self.look()
        known = self.knows(x, y) and self.box[0] == (v.page if v else "")
        if far and not (known or pointed):
            return None
        beside = v is not None and not v.left <= x < v.right
        if v is None:
            if not (known or pointed):
                return None
        elif not v.top <= y < v.bottom or not (beside or known or pointed):
            return None
        if known:
            _, x, y = self.box  # the same pixel each time: a scroll bar is thin
        way = 1 if ask.way in ("down", "end") else -1
        px = way * (BOX_FAR_PX if far else (BOX_LITTLE_PX if ask.little else BOX_PX) * ask.count)
        before = await self.look(True) if beside else None
        if error := await self.send(x, y, px):
            return f"error: {error}"
        after, went = await self._went_along(before, px) if before else (None, 0)
        if not went:
            self.box, self._box_turned = (v.page if v else "", x, y), (x, y, px)
            return "ok"
        if known:
            # At its end a browser hands the wheel on to the page, all of it;
            # less when the page is at its own end.
            lines, went_lines = abs(px) // LINE_PX, abs(went) / self.line
            lines = lines if went_lines > 0.6 * lines else max(1, round(went_lines))
            error = await self._turn(before, -way, lines)
            if after is not None and not error:
                await self._went_along(after, -px)  # what comes next must not take this for its own doing
            self.turned = 0
            return f"error: {error}" if error else "end"
        self.box = None
        if far:
            return None
        return await self._rest(before, after, ask, way, went, abs(px) // LINE_PX)

    async def _went_along(self, before: View, px: int) -> tuple[View | None, int]:
        """How far the page itself went, for a wheel turned beside it."""
        was, goal, went, after = column(before), px / LINE_PX * self.line, 0, None
        t0 = time.monotonic()
        while time.monotonic() - t0 < BOX_LOOK_S:
            await asyncio.sleep(BOX_SETTLE_S)
            after = await self.look(True)
            if after is None or after.page != before.page:
                return after, 0
            now, _ = moved(was, column(after), goal)
            if now and now == went:
                return after, went  # and it is still
            went = now if now and now * px > 0 else 0  # what goes the other way is not our doing
        return after, went

    async def _rest(self, before: View, after: View, ask: Ask, way: int, went: int, lines: int) -> str:
        """It was the page, which went a part of the way: the rest of it."""
        v, status = after, "ok"
        self._learn(before, way, went, lines)
        self._headed(before, way, moved(before, after, went)[1])
        if ask.little:
            pass
        elif not v.posts:
            part = (1 - KEEP) * ask.count - abs(went) / v.height
            status = await self._read_on(v, way, part) if part > 0 else "ok"
        else:
            top, slack = self._top(v, way), max(SLACK, 1.3 * self.line)
            edge = top + slack if way > 0 else top - 8
            passed = [y for y, _ in before.posts if way * (y - edge) > 0 >= way * (y - went - edge)][::way]
            if len(passed) >= ask.count:  # the start of the post that is meant went by: back to it
                off = passed[ask.count - 1] - went - top
                if not -4 <= off <= slack:
                    _, _, error = await self._wheel(v, 1 if off > 0 else -1, abs(off), up=off < 0, full=False)
                    status = f"error: {error}" if error else "ok"
            for _ in range(ask.count - len(passed)):
                if v is None or status != "ok":
                    break
                v, status = await self._post(v, way)
        self.turned += way * lines
        return status

    async def back(self, little: bool = False) -> str:
        """Take the last scroll back, all but a `little`."""
        if self._box_turned is not None:
            (x, y, px), self._box_turned = self._box_turned, None
            keep = min(abs(px), BOX_LITTLE_PX) if little else 0
            px -= keep if px > 0 else -keep
            error = await self.send(x, y, -px) if px else None
            return f"error: {error}" if error else "ok"
        turned, self.turned = self.turned, 0
        v = await self.look()
        if v is None:
            return "error: no page"
        way = 1 if turned > 0 else -1
        keep = max(1, int(LITTLE * (v.bottom - self._top(v, way)) / self.line + 0.02)) if little else 0
        lines = abs(turned) - keep
        error = await self._turn(v, -way if lines > 0 else way, abs(lines)) if lines else None
        return f"error: {error}" if error else "ok"

    async def _read_on(self, v: View, way: int, part: float) -> str:
        """Turn a page to read by a part of its height."""
        px = part * (v.bottom - self._top(v, way))
        if self.measured:  # at once, no second look
            error = await self._turn(v, way, max(1, int(px / self.line + 0.02)))
            return f"error: {error}" if error else "ok"
        # The first time: part of the way, so that enough of what showed before
        # is there after it to measure a line by, then the rest.
        full = await self.look(True)
        part = 0.55 * min(px, v.height)
        after, went, error = await self._wheel(full or v, way, part, up=False, full=True)
        if error:
            return f"error: {error}"
        # A page that does not tell (a PDF) went as far as it was sent.
        left = int((px - (abs(went) or part)) / self.line + 0.02)
        if after is not None and left > 0:
            await self._turn(after, way, left)
        return "ok"

    async def _post(self, v: View, way: int) -> tuple[View | None, str]:
        """Down: the next post to the top, or the rest of one taller than the
        screen. Up: the start of this one, or the one before."""
        # A header may stick only once the page has gone down some: it is
        # known when two scrolls agree.
        k = (v.page, way)
        self._sure[k] = self._sure.get(k, 0)
        new = self._sure[k] < HEADER_SURE
        if new:
            v = await self.look(True) or v
        top = self._top(v, way)
        seen = v.bottom - top
        slack = max(SLACK, 1.3 * self.line)  # a post may rest up to a line lower
        if way > 0:
            here = next((h for y, h in reversed(v.posts) if y <= top + slack), 0)
            # A post that fits the screen is done with, even when it rests a
            # little low and the next one starts just under the edge.
            reach = top + slack + seen if here <= seen else v.bottom - 20
            goal = next((y for y, _ in v.posts if top + slack < y < reach), None)
        else:
            goal = max((y for y, _ in v.posts if y < top - 8), default=None)
            if goal is not None and top - goal > seen:
                goal = None  # a tall post: a screen of it at a time
        px = abs(goal - top) if goal is not None else (1 - KEEP) * seen
        after, went, error = await self._wheel(v, way, px, up=way < 0 and goal is not None, full=new)
        if error:
            return None, f"error: {error}"
        if after is None:
            return None, "ok"
        if not went:
            return after, "end"
        if goal is None:
            return after, "ok"
        if way > 0 and goal - self._top(after, way) <= slack:
            # Under the header just found, that post was at the top all along.
            goal = next((y for y, _ in v.posts if y - self._top(after, way) > slack), goal)
        # Put it right: a line was longer or shorter than thought, or a header
        # came to light. The post's first line must not be covered; up to a
        # line of the post above it may show.
        for _ in range(2):
            off = goal - went - self._top(after, way)
            if -4 <= off < 1.05 * self.line:
                break
            fixed, more, error = await self._wheel(after, 1 if off > 0 else -1, abs(off), up=off < 0, full=False)
            if error or fixed is None or not more:
                break
            after, went = fixed, went + more
        return after, "ok"
