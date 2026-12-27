"""Numbers that stay on screen while Live runs (a setting, off by default):
"click 115" at any time, with no "show numbers" before it.

A control keeps its number for as long as it is there, wherever the page
scrolls to, and only new ones get new numbers. The client draws them faintly,
where the page is empty, and takes them away while the user scrolls. A
browser's own bar shows none until "show numbers", and one person in a post
has one number, not three.

They are read again when the screen has changed: never while the user speaks,
for the client does one thing at a time and a number must not change while it
is being said."""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter, defaultdict
from io import BytesIO
from typing import TYPE_CHECKING, Iterable

from PIL import Image, ImageChops

from .. import web_targets
from . import numbers
from .numbers import MAX_NUMBER, Mark, labels
from .resolve import Found, describe, role_of, wrapped
from .said import name_of

if TYPE_CHECKING:
    from .agent import LiveAgent

TICK_S = 0.1
# Between two reads: this long, and this many times as long as one takes. When
# reads find nothing new (a video plays) the time doubles, up to MOST_S.
GAP_S, SHARE, MOST_S = 0.6, 4, 5.0
REST_S = 2.0  # after a full-screen app, or one that does not answer
SPEAKS_S = 4.0  # music can sound like a user who never stops
SLOW_S = 0.8  # a read this slow leaves old numbers on a page that has moved
RETIRED_S = 4.0  # before a number is given to another control
NEAR_PX = 3
THUMB = 320
LINE_PX = 18  # of text: where the last line of a link begins
ASIDE_FROM = 200  # the numbers of what shows none are above: short ones are for the page
MOVED = 0.25  # this share of the numbered places looks different

Key = tuple[str, str]


def _key(el: dict) -> Key:
    return role_of(el), name_of(el)


def _at(el: dict) -> tuple[int, int, int, int]:
    return tuple(int(el.get(k) or 0) for k in ("x", "y", "w", "h"))  # type: ignore[return-value]


def _near(old: dict, new: dict, way: tuple[int, int]) -> bool:
    (x, y, w, h), there = _at(old), _at(new)
    return all(abs(a - b) <= NEAR_PX for a, b in zip((x + way[0], y + way[1], w, h), there))


def _follow(was: dict[int, dict], rows: list[dict]) -> dict[int, int]:
    """Which row each numbered control is now. One with a name of its own is
    known by it. One of many ("Like") moved the way the nearest of those did."""
    old: dict[Key, list[int]] = defaultdict(list)
    new: dict[Key, list[int]] = defaultdict(list)
    for n, el in was.items():
        old[_key(el)].append(n)
    for i, el in enumerate(rows):
        new[_key(el)].append(i)
    found: dict[int, int] = {}
    moves: list[tuple[int, int, tuple[int, int]]] = []
    for key, ns in old.items():
        if key[1] and len(ns) == 1 and len(new.get(key, ())) == 1:
            found[ns[0]] = new[key][0]
            (x, y, *_), (nx, ny, *_) = _at(was[ns[0]]), _at(rows[new[key][0]])
            moves.append((x, y, (nx - x, ny - y)))
    ways = {way for *_, way in moves}

    def way(el: dict) -> tuple[int, int]:
        if len(ways) < 2:
            return next(iter(ways), (0, 0))
        x, y, *_ = _at(el)
        return min(moves, key=lambda m: abs(m[0] - x) + abs(m[1] - y))[2]

    left = [(n, el, way(el)) for n, el in was.items() if n not in found]
    taken = set(found.values())
    for n, el, to in left:
        i = next((i for i in new.get(_key(el), ()) if i not in taken and _near(el, rows[i], to)), None)
        if i is not None:
            found[n] = i
            taken.add(i)
    # "Follow" is "Following" now: the same button, on a page that is still there.
    rest = [i for i in range(len(rows)) if i not in taken] if moves else []
    for n, el, to in left:
        if n in found:
            continue
        i = next((i for i in rest if role_of(rows[i]) == role_of(el) and _near(el, rows[i], to)), None)
        if i is not None:
            found[n] = i
            rest.remove(i)
    return found


def _bar(rows: list[dict], page: list[int] | None) -> set[int]:
    """A browser's own bar: tabs, buttons, bookmarks. On 27 Dec 2026 it had 65
    of the 130 numbers on screen."""
    if page is None:
        return set()
    x, y, w, h = page
    out = set()
    for i, el in enumerate(rows):
        ex, ey, ew, eh = _at(el)
        if not (x <= ex + ew / 2 < x + w and y <= ey + eh / 2 < y + h):
            out.add(i)
    return out if any(web_targets.address_bar(name_of(rows[i])) for i in out) else set()


def _same_person(rows: list[dict]) -> set[int]:
    """In "(picture) Ann @ann" the three links go to one place: the picture's
    number is enough, or the name's."""
    links = [(i, name_of(el).strip(), _at(el)) for i, el in enumerate(rows) if role_of(el) == "AXLink"]
    out = set()
    for i, name, (x, y, _, h) in links:
        if not re.fullmatch(r"@[\w.\-]+", name):
            continue
        near = 1.5 * h
        # The name is before the handle, or above it.
        named = None
        for j, other, (ox, oy, ow, oh) in links:
            beside = abs(oy + oh / 2 - y - h / 2) < h / 2 and 0 <= x - ox - ow + NEAR_PX < near
            above = abs(ox - x) <= NEAR_PX and 0 <= y - oy - oh + NEAR_PX < h / 2
            if j != i and not other.startswith("@") and (beside or above):
                named = j
        left, top = _at(rows[named])[:2] if named is not None else (x, y)
        pictured = any(
            j not in (i, named) and abs(ow - oh) <= NEAR_PX and ow > near
            and 0 <= left - ox - ow + NEAR_PX < near and oy - h < top < oy + oh
            for j, _, (ox, oy, ow, oh) in links
        )  # fmt: skip
        if named is not None or pictured:
            out.add(i)
        if named is not None and pictured:
            out.add(named)
    return out


def renumber(
    marks: dict[int, Mark],
    rows: list[dict],
    now: float,
    retired: Iterable[int] = (),
    page: list[int] | None = None,
) -> dict[int, Mark]:
    """Numbers for what can be clicked now, by the ones there were. A control
    named with a number ("5" on a calculator) has that one or none does."""
    aside = _bar(rows, page) | _same_person(rows)
    own: dict[int, int] = {}
    for i, el in enumerate(rows):
        if (
            i not in aside
            and re.fullmatch(r"[1-9]\d{0,2}", name := name_of(el).strip())
            and numbers.meant(int(name)) == int(name)
        ):
            own.setdefault(int(name), i)
    was = {n: m.found.element for n, m in marks.items() if m.found.element is not None}
    now_at = _follow(was, rows)
    own.update((n, i) for n, i in now_at.items() if name_of(rows[i]).strip() == str(n))
    kept = {n: i for n, i in now_at.items() if own.get(n, i) == i}
    has = set(kept.values())
    for n, i in own.items():
        if i not in has and n not in kept and n <= MAX_NUMBER:
            kept[n] = i
            has.add(i)
    # One that shows now, or no longer does, gets a number of the other kind.
    kept = {n: i for n, i in kept.items() if n not in was or marks[n].aside == (i in aside)}
    has = set(kept.values())
    new = [i for i in range(len(rows)) if i not in has and i not in aside]
    # A number that was on something else a moment ago waits, but not on another
    # page: that one starts from 1, as every page does.
    waits = {*was, *retired} if len(kept) * 4 >= len(was) else set()
    free = [n for n in labels(len(new), frozenset({*kept, *own, *waits})) if n <= MAX_NUMBER]
    if len(free) < len(new):
        free = [n for n in labels(len(new), frozenset({*kept, *own})) if n <= MAX_NUMBER]
    kept.update(zip(free, new))
    low = range(1, ASIDE_FROM + 1)
    hidden = [i for i in sorted(aside) if i not in has]
    kept.update(zip(labels(len(hidden), frozenset({*kept, *own, *low})), hidden))
    kept = {n: i for n, i in kept.items() if n <= MAX_NUMBER}
    out = {}
    for n, i in sorted(kept.items(), key=lambda k: k[1]):
        el = rows[i]
        x, y, w, h = _at(el)
        at = marks[n].at if now_at.get(n) == i else now
        out[n] = Mark(n, Found(x + w // 2, y + h // 2, describe(el), "ax", 0.0, element=el), at=at, aside=i in aside)
    return out


def places(marks: Iterable[Mark]) -> list[list[int]]:
    """Each number and the box its tag goes on: of a link that wraps, its own
    last line. The top of its box is the text before it (seen on a page,
    27 Dec 2026). Links of one height below each other are a menu's rows."""
    shown = [(m.n, m.found.element or {}) for m in marks if not m.aside]
    rows = Counter((_at(el)[0], _at(el)[3]) for _, el in shown if role_of(el) == "AXLink")
    out = []
    for n, el in shown:
        x, y, w, h = _at(el)
        if wrapped(el) and rows[x, h] < 3:
            y, w, h = y + h - LINE_PX, min(w, 2 * LINE_PX), LINE_PX
        out.append([n, x, y, w, h])
    return out


class Tags:
    def __init__(self, agent: LiveAgent):
        self.agent = agent
        self.on = False
        self.marks: dict[int, Mark] = {}
        self.shown = False  # they are on screen, or away for a scroll only
        self.stale = True  # to be read again, though the screen may not have changed
        self._retired: dict[int, float] = {}
        self._task: asyncio.Task | None = None
        self._seen = -1  # frames changed when they were last read
        self._soonest = self._next = float("-inf")
        self._gap = GAP_S
        self._picture: Image.Image | None = None  # the screen they were read from
        self._compared: tuple[int, bool] = (-1, False)
        self.read_s = 0.0
        self._reads: list[float] = []
        self._since = 0.0

    # ----------------------------------------------------------- on and off
    def start(self) -> None:
        if not self.on:
            self.on = self.stale = True
            self._reads, self._since = [], self.agent.s.clock.now()
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if not self.on:
            return
        self.on = False
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await self.hide()
        self.marks, self._retired = {}, {}
        tel, reads = getattr(self.agent.s, "telemetry", None), self._reads
        if tel is not None and reads:
            ms = [round(t * 1000) for t in sorted(reads)]
            on_s = round(self.agent.s.clock.now() - self._since)
            tel.event("live_tags", reads=len(ms), ms=ms[len(ms) // 2], slowest_ms=ms[-1], s=on_s)

    def covered(self) -> None:
        """Other numbers were drawn, or taken away: these are not there."""
        self.shown, self.stale = False, True

    async def hide(self) -> None:
        if self.shown:
            await self._draw({})
        self.covered()

    async def _draw(self, marks: dict[int, Mark]) -> None:
        self.shown = bool(marks)
        await self.agent.s.emit("ink.draw", shape="numbers", params={"marks": places(marks.values()), "quiet": True})

    # -------------------------------------------------------------- reading
    async def _run(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                await self.look()
            except Exception as exc:
                self.agent.metrics.errors.append(f"tags: {type(exc).__name__}: {exc}"[:200])
                self._soonest = self.agent.s.clock.now() + REST_S

    def _away(self) -> bool:
        """The page moves by itself, a task has the screen, or nobody may see it."""
        a = self.agent
        job = getattr(a.s, "job", None)
        return (
            a.lesson is not None
            or (a.glide is not None and not a.glide.waits)
            or getattr(a.s, "frames_held", None) is not None
            or (job is not None and not job.done())
        )

    def _speaks(self, now: float) -> bool:
        ear, events = self.agent.ear, self.agent.metrics.speech_events
        vad = getattr(ear, "vad", None)
        if vad is not None:
            return bool(vad.utterance_s) and now - ear.started_t < SPEAKS_S
        return bool(events) and events[-1][1] and now - events[-1][0] < SPEAKS_S

    async def look(self) -> None:
        """Read the screen again when it is time to."""
        a, s = self.agent, self.agent.s
        now, changes = s.clock.now(), s.ring.changes
        if a.closed or a.board is not None:
            return
        if self._away():
            return await self.hide()
        if a.act_lock.locked() or self._speaks(now) or now < self._soonest:
            return
        if not self.stale and changes == self._seen:
            return
        far = self.stale or self._moved(changes)
        if not far and now < self._next:
            return
        if far and self.shown and self.read_s > SLOW_S:
            await self._draw({})
        self._picture = self._thumb()
        t0 = time.monotonic()
        rows = await s.clickable()
        self.read_s = time.monotonic() - t0
        self._reads.append(self.read_s)
        now = s.clock.now()
        self._soonest = now + max(GAP_S, SHARE * self.read_s)
        if not self.on or a.closed or a.board is not None:
            return
        full = getattr(s, "full_screen", False) is True
        if not rows or full:
            await self.hide()
            self._soonest, self._seen, self.stale = now + REST_S, changes, rows is None
            return
        self._seen, self.stale = changes, False
        was = [(n, m.rect) for n, m in self.marks.items()]
        self.take(rows)
        same = was == [(n, m.rect) for n, m in self.marks.items()]
        self._gap = min(MOST_S, self._gap * 2) if same else GAP_S
        self._next = now + self._gap
        await self._draw(self.marks)

    def take(self, rows: list[dict]) -> dict[int, Mark]:
        """These controls are on screen now."""
        now = self.agent.s.clock.now()
        self._retired = {n: t for n, t in self._retired.items() if now - t < RETIRED_S}
        page = getattr(self.agent.s, "page", None)
        was, self.marks = self.marks, renumber(self.marks, rows, now, self._retired, page)
        self._retired.update((n, now) for n in was if n not in self.marks)
        return self.marks

    def _thumb(self) -> Image.Image | None:
        frame = self.agent.s.ring.newest()
        if frame is None:
            return None
        try:
            with Image.open(BytesIO(frame.jpeg)) as im:
                im.draft("L", (THUMB, THUMB))
                return im.convert("L").resize((THUMB, max(1, round(THUMB * frame.height / frame.width))))
        except Exception:
            return None

    def _moved(self, changes: int) -> bool:
        """Many of the numbered places look different: a scroll or another
        page, and not a video that plays between them."""
        if self._compared[0] == changes:
            return self._compared[1]
        now, was, frame = self._thumb(), self._picture, self.agent.s.ring.newest()
        moved = True
        if now is not None and was is not None and frame is not None and now.size == was.size and self.marks:
            k = THUMB / frame.width
            diff = ImageChops.difference(now, was).point(lambda v: 255 if v > 24 else 0)
            boxes = [m.rect for m in self.marks.values() if m.rect and not m.aside]
            hits = sum(
                diff.crop((int(x * k), int(y * k), int((x + w) * k) + 1, int((y + h) * k) + 1)).getbbox() is not None
                for x, y, w, h in boxes
            )
            moved = hits >= MOVED * len(boxes)
        self._compared = changes, moved
        return moved
