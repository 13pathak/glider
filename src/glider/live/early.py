"""Does a command in the first pause after it, before it is certain that the
user is done. Only what can be undone: a scroll, the grid, the numbers, the
next tab, "keep scrolling" and what steers it. A click waits for the end.

When the user goes on, the whole utterance comes too (`went_on`):
"scroll down ... three posts" moves two more; "show grid ... 53 A" picks from
the grid that shows; "scroll down ... and open the first video" leaves the
rest to the model; for anything else the early part is taken back."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ..audio.utterance import is_stop
from . import learned, numbers, scroll, tabs

if TYPE_CHECKING:
    from .agent import LiveAgent

_BACK = {"next": "previous", "previous": "next"}


@dataclass
class _Done:
    started: float
    text: str
    kind: str
    ask: Any
    acted: bool = False  # by us: the model may have been quicker
    act_t: float | None = None  # when something was last done before it
    tags: bool = False  # the numbers that stay were on screen


class Early:
    def __init__(self, agent: LiveAgent):
        self.agent = agent
        self.done: _Done | None = None

    def _ask(self, text: str) -> tuple[str, Any] | None:
        a = self.agent
        if a.duplex and is_stop(text):
            return None  # it stops everything, which cannot be taken back
        g = a._glide_ask(text)
        if g is not None:
            return ("glide", g) if g.kind in ("on", "mouse", "stop", "wait", "pace") else None
        # As if no numbers showed: "no" and "cancel" alone may go on.
        n = numbers.command(text, shown=False)
        if n is None and a.board is not None and not numbers.drops(text):
            n = numbers.command(text, grid=a.board.grid is not None)  # "high grid", "high numbers"
            n = n if n is not None and n.kind == "hide" else None
        if n is not None and (n.kind == "keep" or n.kind == "hide" and a.tags.on):
            return None  # it changes a setting
        if n is not None:
            return ("numbers", n)
        # One word may be the first of two: "next" is a scroll, "next tab" not.
        w = scroll.command(text) if len(text.split()) > 1 else None
        if w is not None:
            return ("scroll", w) if w.way in ("up", "down") else None
        t = tabs.command(text) if a.s.platform == "windows" else None
        return ("tab", t) if t is not None and t.kind in _BACK else None

    async def heard(self, text: str, started: float) -> bool:
        a = self.agent
        text = a.learned.meant(text)
        if a.closed or a.heard_stop or a.lesson is not None or (ask := self._ask(text)) is None:
            return False
        if self.done is not None and self.done.started == started:
            return False  # more of the same utterance: its end tells what is left to do
        done = self.done = _Done(started, text, *ask, act_t=a.last_act_t, tags=a.tags.shown)
        t = a.s.clock.now()
        a._ear_status = ""
        await a._heard_here(text, started, early=True)
        done.acted = a._ear_did is not None and a._ear_did >= t
        return True

    async def went_on(self, text: str, started: float) -> bool:
        """The whole of an utterance whose first part was done. True: nothing
        is left to do for it here."""
        a, done = self.agent, self.done
        if done is None or done.started != started:
            return False
        self.done = None
        ask = self._ask(text)
        if ask == (done.kind, done.ask):
            return True
        if not done.acted:
            return False
        more = scroll.command(text) if done.kind == "scroll" else None
        if more is not None and more.page != done.ask.page:
            more = None  # "scroll down ... the page": it may have moved a pop-up
        if more is not None and more.way == done.ask.way and not more.little and more.count >= done.ask.count:
            if more.count > done.ask.count and "nothing more" not in a._ear_status:
                await a._scroll_heard(replace(more, count=more.count - done.ask.count), a.s.clock.now())
            return True
        if more is not None and more.way == done.ask.way and more.little and "nothing more" not in a._ear_status:
            await self._scroll_less(done)
            return True
        if ask is not None and ask[0] == "glide":
            return False  # it goes on from what runs
        first, whole = learned.plain(done.text), learned.plain(text)
        rest = whole[len(first) :].strip() if whole.startswith(first + " ") else ""
        if not a._knows(text) and rest:
            if a._knows(rest):
                await a._heard_here(rest, a.s.clock.now())
                return True
            if re.match(r"(?:and|then) ", rest) and done.kind != "tab":
                a._ear_did = None
                a._scrolled = done.kind == "scroll"  # the model's own scroll for it is done
                return False
        await self._undo(done)
        a._ear_did = None
        return False

    async def _scroll_less(self, done: _Done) -> None:
        a = self.agent
        async with a.act_lock:
            with a.s.live_turn() as held:
                if held:
                    await a._scroll_back(done.ask, little=True)
        a._ear_did = a.s.clock.now()

    async def _undo(self, done: _Done) -> None:
        a = self.agent
        if done.kind == "numbers":
            if done.ask.kind != "hide":
                await a.hide_numbers()
                if done.tags:
                    await a.tags.back()  # "click two" may be what was meant
        elif done.kind == "glide":
            if done.ask.kind in ("on", "mouse"):
                await a._end_glide()
        else:
            async with a.act_lock:
                with a.s.live_turn() as held:
                    if held and done.kind == "tab":
                        await a.s.live_act([f"press {tabs._KEYS[_BACK[done.ask.kind]]}"])
                    elif held and "nothing more" not in a._ear_status:
                        await a._scroll_back(done.ask)
            a._last_way = None
        a.last_act_t = done.act_t  # as if it had not been done
