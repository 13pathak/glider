"""How the speech model on this computer writes what this user says. It wrote
"sugared" for "show grid" and got one in five of the user's own right (27 Dec
2026); the online model, a second later, understood. So a hearing that means
nothing else is kept with the command it was said for:

- in a lesson ("learn my voice"): Glider names a command, the user says it;
- by itself: the model did that command after the hearing.

Twice the same, or once when it is written nearly like the command.

Only commands that can be undone are learned, never a click. The file stays on
this computer and holds nothing but such hearings.
"""

from __future__ import annotations

import json
import os
import re
from contextlib import suppress
from difflib import SequenceMatcher
from pathlib import Path

from .. import legacy
from ..audio.utterance import is_stop
from . import cursor, desktops, glide, numbers, scroll, shot, tabs

FILE_NAME = "voice-learned.json"
PHRASES = (
    "show grid", "hide grid", "show numbers", "hide numbers", "scroll down", "scroll up", "keep scrolling",
    "faster", "slower",
)  # fmt: skip
MOST = 60  # hearings kept
WORDS = 4  # in one
ALIKE, CLOSE = 0.58, 0.8  # how alike a hearing and its command must be written; enough at once
TWICE = 2
# Words people say to someone else, or to answer. With one of them it is talk:
# distorted test voices had "hi Greg", "so good" and "your number" learned.
TALK = frozenset(
    "yes yeah yep okay ok sure right thanks thank hello hi hey bye sorry really good great nice cool fine well what why "
    "who how when where which maybe please never always nothing something anything everything here there this that these "
    "those that's it's it is are was were be been i i'm i'll you your you're he his she her we our they their them my me "
    "mine no not don't can't so too very just then than and or but if of for from with about in at a an the do does did "
    "have has had will would could should can may call calling called tell told say said think know want need see saw got "
    "school home work today tomorrow true later wait one two three".split()
)


def path() -> Path:
    return legacy.data_home() / FILE_NAME


def plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w' ]+", " ", text.casefold().replace("’", "'")).split())


def means(text: str) -> tuple | None:
    """What it is as a command, whatever shows on the screen."""
    if (g := glide.command(text, on=True)) is not None:
        return ("glide", g)
    if (n := numbers.command(text, shown=True, grid=True)) is not None:
        return ("numbers", n)
    if (w := scroll.command(text, "down")) is not None:
        return ("scroll", w)
    for of in (tabs.command, desktops.command, shot.command, lambda t: cursor.click(t, True), cursor.command):
        if (other := of(text)) is not None:
            return ("other", other)
    return ("stop", None) if is_stop(text) else None


def alike(a: str, b: str) -> float:
    return SequenceMatcher(None, a.replace(" ", ""), b.replace(" ", ""), autojunk=False).ratio()


def learnable(text: str, phrase: str) -> bool:
    """Whether `text` may stand for `phrase` from now on."""
    t = plain(text)
    words = t.split()
    if phrase not in PHRASES or not words or len(words) > WORDS or len(t) > 40 or len(t) < 4:
        return False
    if set(words) & TALK or re.search(r"\d", t) or means(t) is not None:
        return False
    near = alike(t, phrase)
    return near >= ALIKE and near >= max(alike(t, p) for p in PHRASES)


class Learned:
    def __init__(self, file: Path | None = None):
        self.file = path() if file is None else file
        self.known: dict[str, str] = {}
        self.seen: dict[str, list] = {}  # hearing -> [command, how often]
        with suppress(OSError, ValueError, AttributeError, TypeError):
            data = json.loads(self.file.read_text(encoding="utf-8"))
            # Checked again: the commands may have changed since, or the file.
            self.known = {t: p for t, p in data["known"].items() if learnable(t, p)}
            self.seen = {t: [p, int(n)] for t, (p, n) in data.get("seen", {}).items() if learnable(t, p)}

    def meant(self, text: str) -> str:
        """The command `text` stands for, else `text`."""
        return self.known.get(plain(text), text)

    def add(self, text: str, phrase: str) -> bool:
        """From now on `text` is `phrase`."""
        t = plain(text)
        if not learnable(t, phrase):
            return False
        if self.known.get(t, phrase) != phrase:
            # Written for two commands: it tells neither.
            del self.known[t]
            self._save()
            return False
        self.seen.pop(t, None)
        if t not in self.known and len(self.known) < MOST:
            self.known[t] = phrase
            self._save()
        return t in self.known

    def noticed(self, text: str, phrase: str) -> bool:
        """The user said `phrase`, and it was heard here as `text`. Whether
        that is learned now."""
        t = plain(text)
        if t in self.known or not learnable(t, phrase):
            return False
        was, n = self.seen.get(t, (phrase, 0))
        if alike(t, phrase) >= CLOSE or was == phrase and n + 1 >= TWICE:
            return self.add(t, phrase)
        self.seen[t] = [phrase, n + 1 if was == phrase else 1]
        while len(self.seen) > MOST:
            del self.seen[next(iter(self.seen))]
        self._save()
        return False

    def forget(self, text: str | None = None) -> None:
        """One hearing, or all of them."""
        if text is None:
            self.known, self.seen = {}, {}
        else:
            self.known.pop(plain(text), None)
            self.seen.pop(plain(text), None)
        self._save()

    def _save(self) -> None:
        """A full disk costs the hearing, never the command."""
        with suppress(OSError):
            self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = self.file.with_suffix(".tmp")
            fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"known": self.known, "seen": self.seen}, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.file)


# ------------------------------------------------------------------ the lesson
TIMES, TRIES = 2, 4  # understood so often, or said so often: the next one
WAITS_S = 40.0  # nothing said for so long: it is over
_POLITE = r"(?:(?:please|glider|hey|ok|okay|can you|could you) )*"
_LEARN = re.compile(_POLITE + r"(?:learn|train|teach)(?: (?:my|to my|on my|for my))? voice(?: commands)?(?: please)?")
_FORGET = re.compile(_POLITE + r"forget (?:my voice|what you learned|my voice commands)(?: please)?")
_END = re.compile(r"(?:stop|cancel|end|quit|enough|never ?mind)(?: (?:it|learning|the lesson))?")


def command(text: str) -> str | None:
    """ "learn", "forget" or None."""
    t = plain(text)
    return "learn" if _LEARN.fullmatch(t) else "forget" if _FORGET.fullmatch(t) else None


class Lesson:
    """Asks for one command after the other. `heard` answers what to show."""

    def __init__(self, learned: Learned, now: float):
        self.learned, self.t = learned, now
        self.i = self.right = self.tries = self.new = 0
        self.over = False

    def ask(self) -> str:
        return f'Say "{PHRASES[self.i]}" ({self.i + 1} of {len(PHRASES)}). "Cancel" ends this.'

    def late(self, now: float) -> bool:
        return now - self.t > WAITS_S

    def heard(self, text: str, now: float) -> str:
        self.t, phrase = now, PHRASES[self.i]
        if _END.fullmatch(plain(text)):
            self.over = True
            return self._done()
        self.tries += 1
        if means(self.learned.meant(text)) == means(phrase):
            self.right += 1
        elif self.learned.noticed(text, phrase):
            self.right += 1
            self.new += 1
        if self.right < TIMES and self.tries < TRIES:
            return f'Again: "{phrase}".'
        self.i, self.right, self.tries = self.i + 1, 0, 0
        if self.i == len(PHRASES):
            self.over = True
            return self._done()
        return self.ask()

    def _done(self) -> str:
        n = self.new
        return (
            f"Done. I learned {n} new way{'' if n == 1 else 's'} you say them." if n else "Done. Nothing new to learn."
        )
