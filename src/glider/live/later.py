"""What is to be done later: once something shows on the screen (`wait for
"Upload complete"`), or once what Glider is doing is done ("after that, open
Notepad"). "Scratch that" takes the last one back.

Waiting needs no model: the page is read on this computer, once a second and
only while the window it began in is in front. So what follows never happens
in another window the user has gone to. The lines that follow pass the same
checks as any other, with the words the user said when asking."""

from __future__ import annotations

import asyncio
import contextlib
import re
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .. import web_targets

if TYPE_CHECKING:
    from .agent import LiveAgent

WAIT_S = 300  # when the model says no time
MAX_WAIT_S = 3600
LOOK_S = 1.0  # between two looks, for the first minute
SLOW_LOOK_S = 2.0
GONE_LOOKS = 3  # a page that redraws can lack its words for a moment
SETTLE_S = 0.4  # from the words to the control that comes with them
TURN_S = 20.0  # for whatever else is acting to end
JOBS = 8

LINE = re.compile(r"""^wait\s+(for|until|gone)\s+@?(?:"([^"]+)"|'([^']+)')(?:\s+(\d{1,4}))?\s*$""", re.I)

_NEXT = re.compile(
    r"^(?:(?:and|ok|okay|please) )?(?:after (?:that|this)|then|afterwards|(?:when|once|as soon as) (?:(?:that|this|it)(?:'?s| is| has)?|you(?:'re| are)) (?:done|finished|ready|over|complete))"
    r"(?:,| )+(?=\S+ ?\S)",
    re.I,
)
_DROP = re.compile(
    r"(?:no )?(?:scratch|cancel|forget|drop|skip) (?:that|it|the last one)|never ?mind(?: that)?|forget about (?:that|it)"
)
_STOP_WAITING = re.compile(r"(?:stop|cancel|quit|don'?t) (?:the )?wait(?:ing)?(?: for (?:it|that))?")

# Set in the task that does what was put off: what the user has said since
# then is not about it.
NOW: ContextVar[bool] = ContextVar("later_now", default=False)


@dataclass(frozen=True)
class Wait:
    words: str
    gone: bool = False  # until they are gone
    limit_s: int = WAIT_S


def line(text: str) -> Wait | None:
    """The model's line: wait for "Upload complete" 600, wait gone "Loading"."""
    m = LINE.match(text.strip())
    words = (m[2] or m[3]).strip() if m else ""
    if not words:
        return None
    return Wait(words, m[1].lower() == "gone", min(max(int(m[4] or WAIT_S), 1), MAX_WAIT_S))


def after(text: str) -> str | None:
    """What comes after "after that", or None."""
    m = _NEXT.match(text.strip())
    return text.strip()[m.end() :] if m else None


def drops(text: str) -> bool:
    t = " ".join(re.sub(r"[.!?,]+", " ", text.casefold()).split())
    return bool(_DROP.fullmatch(t) or _STOP_WAITING.fullmatch(t))


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


class Later:
    def __init__(self, agent: LiveAgent):
        self.agent = agent
        self.wait: Wait | None = None
        self.jobs: list[str] = []
        self.words = ""  # what the user said when asking for what is done now
        self._waiting: asyncio.Task | None = None
        self._next: asyncio.Task | None = None
        self.window = self._window  # for tests

    # ------------------------------------------------------------- waiting
    def _window(self) -> tuple[int, str] | None:
        from . import everyday

        hand = self.agent.hand or everyday.hand()
        return hand.front() if hand is not None and hasattr(hand, "front") else None

    async def _still(self, w: Wait, front) -> bool:
        """The window it began in is in front. Words also go when the user
        changes the tab, which the title tells."""
        now = await asyncio.to_thread(self.window)
        return now == front if w.gone else (now and now[0]) == (front and front[0])

    async def shows(self, words: str) -> bool | None:
        """Whether the page, or a control of the app, in front shows `words`.
        None: it cannot be read."""
        a, known = self.agent, False
        with contextlib.suppress(Exception):
            if a.s.selects_text():
                found = await a.s.text_spots(words)
                if found is not None:
                    known = True
                    if found[0]:
                        return True
        with contextlib.suppress(Exception):
            rows = await a.resolver.ax_query()
            if rows is not None:
                known, want = True, f" {_plain(words)} "
                if any(want in f" {_plain(web_targets.name(r))} " for r in rows):
                    return True
        return False if known else None

    async def begin(self, w: Wait, lines: list[str]) -> dict:
        """Wait here, away from the model, then run `lines`."""
        a = self.agent
        front = await asyncio.to_thread(self.window)
        now = await self.shows(w.words)
        if now is None:
            return {"ok": False, "error": f"this window's text cannot be read, so Glider cannot wait for {w.words!r}"}
        if now and not w.gone:
            return {
                "ok": False,
                "error": f"{w.words!r} is on the screen already: do the rest now, if that is what was meant",
            }
        if not now and w.gone:
            return {
                "ok": False,
                "error": f"{w.words!r} is not on the screen: name words that are there until it is over",
            }
        self.stop_waiting()
        self.wait = w
        self._waiting = asyncio.create_task(self._watch(w, lines, front, a._words_said()))
        how = "gone" if w.gone else "there"
        return {
            "ok": True,
            "note": f"Waiting. Glider does the rest by itself once {w.words!r} is {how}. Say so in a few words and end the turn.",
        }

    async def _watch(self, w: Wait, lines: list[str], front: tuple[int, str] | None, said: str) -> None:
        a, clock = self.agent, self.agent.s.clock
        began, looks = clock.now(), 0
        try:
            while (spent := clock.now() - began) < w.limit_s:
                await asyncio.sleep(LOOK_S if spent < 60 else SLOW_LOOK_S)
                if not await self._still(w, front):
                    looks = 0
                    continue
                now = await self.shows(w.words)
                looks = looks + 1 if now is not None and now != w.gone else 0
                if looks >= (GONE_LOOKS if w.gone else 1):
                    break
            else:
                a._log_here("live_wait", False, "ear", None)
                await a.s.emit("say", text=f"I stopped waiting for “{w.words}”")
                return
            await asyncio.sleep(SETTLE_S)
            if not await self._still(w, front):
                return await a.s.emit("say", text=f"“{w.words}” came, but the window changed: I did nothing")
            self.wait = None  # from here on it is an act like any other
            out = await self._act(lines, said) if lines else {"ok": True}
            a._log_here("live_wait", bool(out.get("ok")), "ear", None)
            if not out.get("ok"):
                await a.backend.send_text(
                    f"[Glider note] {w.words!r} is {'gone' if w.gone else 'there'}, but what was to follow failed: {out.get('error')}"[
                        :500
                    ]
                )
            elif not lines:
                await a.s.emit("say", text=f"“{w.words}” is {'gone' if w.gone else 'there'}")
        finally:
            if self.wait is w:
                self.wait = None

    async def _act(self, lines: list[str], said: str) -> dict:
        a = self.agent
        NOW.set(True)
        end = a.s.clock.now() + TURN_S
        while True:
            a._last_act, a._clicked, a._scrolled, self.words = None, -1, False, said
            try:
                out = await a.tool_act(lines)
            finally:
                self.words = ""
            if out.get("done") or "busy" not in str(out.get("error")) or a.s.clock.now() > end:
                return out
            await asyncio.sleep(0.3)

    def stop_waiting(self) -> Wait | None:
        was, self.wait = self.wait, None
        if was is not None and self._waiting is not None and self._waiting is not asyncio.current_task():
            self._waiting.cancel()
        return was

    # --------------------------------------------------------------- next
    def busy(self) -> bool:
        a = self.agent
        return self.wait is not None or a.act_lock.locked() or a.s.turn_busy()

    async def heard(self, text: str) -> str | None:
        """What is left to do now of what the user said, or None when this
        took care of it."""
        a = self.agent
        if drops(text) and (self.jobs or self.wait is not None):
            a._ear_did = a.s.clock.now()
            if self.jobs:
                was = f"Dropped: {self.jobs.pop()}"
            else:
                was = f"No longer waiting for “{self.stop_waiting().words}”"
            await a.s.emit("say", text=was)
            return None
        rest = after(text)
        if rest is None:
            return text
        if not (self.jobs or self.busy()) or a.offline:
            return rest if a._knows(rest) else text  # nothing to wait for
        a._ear_did = a.s.clock.now()
        if len(self.jobs) >= JOBS:
            await a.s.emit("say", text=f"{JOBS} things are waiting already")
            return None
        self.jobs.append(rest)
        await a.s.emit("say", text=f"Next: {rest}"[:200])
        if self._next is None or self._next.done():
            self._next = asyncio.create_task(self._go_on())
        return None

    async def _go_on(self) -> None:
        NOW.set(True)
        a = self.agent
        while self.jobs:
            while self.busy():
                await asyncio.sleep(0.2)
            if a.closed or not self.jobs:
                return
            text = self.jobs.pop(0)
            a._last_act, a._clicked, a._scrolled = None, -1, False
            if a._knows(text):
                # Words with a window of their own: nothing said since is about them.
                await a._heard_here(text, a.s.clock.now(), early=True)
            else:
                a._ear_did, a._heard = None, text
                await a.backend.send_text(f"[The user asked for this earlier, to come now] {text}"[:600])
            await asyncio.sleep(0.5)

    def drop(self) -> None:
        """Stop, or the end of Live: nothing is done later."""
        self.jobs.clear()
        self.stop_waiting()
        if self._next is not None and self._next is not asyncio.current_task():
            self._next.cancel()
