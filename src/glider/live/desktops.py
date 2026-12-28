"""Windows' virtual desktops: "switch desktop", "next desktop", "desktop 2".
And its Start menu, which is in no window: a search for a control named
"Windows button" finds none.

Understood here, without the model: on 22 Dec 2026 it pressed ctrl+tab (the
browser's next tab) or nothing. Windows keeps which desktop shows, and how many
there are, in the registry, so a switch that did not happen is never reported
as done."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

from .numbers import WORDS

_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"
_ORDER = {w: i + 1 for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth".split())}
_N = "|".join([*list(WORDS)[:9], r"[1-9]"])
_ASK = re.compile(
    r"(?:(?:please|glider|now|ok|okay),? )*"
    r"(?P<verb>(?:swi(?:tch(?:ed)?|t|ch)|change|go|move|jump|take me|swap)(?: back| over)?(?: to)? |to )?"
    r"(?:the |my |another |a different )?"
    rf"(?P<which>next|previous|prev|last|other|left|right|{'|'.join(_ORDER)})? ?"
    rf"(?:virtual )?desktops?(?: (?:number )?(?P<n>{_N}|too|tool))?(?: please)?"
)
_LINE = re.compile(rf"desktop (next|previous|switch|start|{_N})", re.I)
NEXT, PREVIOUS, SWITCH, START = "next", "previous", "switch", "start"
# "Step" is how "start" was heard. "Start button" alone may be one on a page.
_MENU = r"windows(?: (?:start|step))? (?:button|key|menu|icon|logo)|start menu"
_START = re.compile(
    rf"(?:(?:please|glider|now|ok|okay),? )*(?:(?:click|press|open|show|tap|hit)(?: on)? )?(?:the )?(?:{_MENU})(?: please)?"
)
_START_LINE = re.compile(rf'press (?:win|windows|cmd|super|meta)|click @"(?:the )?(?:{_MENU})"', re.I)


@dataclass(frozen=True)
class Ask:
    to: str | int  # next | previous | switch | its number, from 1 | start: the Start menu


def command(text: str) -> Ask | None:
    """The desktop a whole utterance asks for. "Show desktop" is not one."""
    t = " ".join(re.sub(r"[.!?,]+", " ", text.casefold()).split())
    if _START.fullmatch(t):
        return Ask(START)
    m = _ASK.fullmatch(t)
    if not m:
        return None
    if m["n"] in ("too", "tool"):
        return Ask(2) if m["verb"] else None  # "my desktop too" is talk
    if m["n"]:
        return Ask(WORDS.get(m["n"]) or int(m["n"]))
    which = m["which"]
    if which in _ORDER:
        return Ask(_ORDER[which])
    if which in ("next", "right"):
        return Ask(NEXT)
    if which in ("previous", "prev", "last", "left"):
        return Ask(PREVIOUS)
    # "Go to desktop" may mean the empty desktop: only these say which.
    if (
        which == "other"
        or "another" in t
        or "different" in t
        or re.match(r"(?:.* )?(?:swi(?:tch(?:ed)?|t|ch)|change|swap)\b", t)
    ):
        return Ask(SWITCH)
    return None


def line(text: str) -> Ask | None:
    """The model's line for it: `desktop next`, `desktop 2`, `press win`."""
    if _START_LINE.fullmatch(text.strip()):
        return Ask(START)
    m = _LINE.fullmatch(text.strip())
    if not m:
        return None
    to = m[1].lower()
    return Ask(to if to in (NEXT, PREVIOUS, SWITCH, START) else WORDS.get(to) or int(to))


def where() -> tuple[int, int] | None:
    """(the desktop that shows, from 1; how many there are), or None when
    Windows does not say."""
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY) as k:
            ids = winreg.QueryValueEx(k, "VirtualDesktopIDs")[0]
            now = winreg.QueryValueEx(k, "CurrentVirtualDesktop")[0]
    except OSError:
        return None
    all_ = [bytes(ids[i : i + 16]) for i in range(0, len(ids) - 15, 16)]
    return (all_.index(bytes(now)) + 1, len(all_)) if bytes(now) in all_ else None


def steps(ask: Ask, at: tuple[int, int] | None) -> int | str:
    """How many desktops to the right (negative: left), or why it cannot be."""
    if at is None:
        if isinstance(ask.to, int):
            return "Windows does not say which desktop this is; say next or previous desktop"
        return -1 if ask.to == PREVIOUS else 1
    now, count = at
    if count < 2:
        return "there is only one desktop"
    if ask.to == SWITCH:
        return 1 if now < count else -1
    want = ask.to if isinstance(ask.to, int) else now + (1 if ask.to == NEXT else -1)
    if isinstance(ask.to, int) and want > count:
        return f"there are only {count} desktops"
    if not 1 <= want <= count:
        return f"desktop {now} is the {'last' if want > count else 'first'} one"
    return want - now
