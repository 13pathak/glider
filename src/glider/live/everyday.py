"""Short everyday commands, done on this computer: "copy that", "undo",
"volume up", "next song", "minimize", "open Notepad".

On 1 Jan 2027 all of these still waited for the online model. Only a whole
utterance counts. Enter is not here, as it can send a message, and neither is
closing a window. What needs the screen to be understood stays the model's."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from typing import Protocol

from .. import instant
from ..commands import quote

_POLITE = re.compile(r"^(?:(?:please|glider|hey|now|ok|okay|and|just|can you|could you) )+|(?: (?:please|now))+$")
_IT = r"(?: (?:that|this|it))?"
_PAGE = r"(?: (?:the |this )?(?:page|screen))?"
_SOUND = r"(?:the )?(?:volume|sound)"
_TUNE = r"(?:the |this |that )?(?:music|song|track|video|sound)"
_WINDOW = r"(?: (?:(?:the|this|that|my) )?(?:current )?(?:window|app))?"

# What is said, and the key that does it. Each can be undone or said again.
_KEYS: dict[str, tuple[str, tuple[str, ...]]] = {
    "copy": (rf"copy{_IT}", ("ctrl+c",)),
    "cut": (r"cut (?:that|this|it)", ("ctrl+x",)),
    "paste": (rf"paste{_IT}(?: (?:here|in))?", ("ctrl+v",)),
    "undo": (rf"undo{_IT}", ("ctrl+z",)),
    "redo": (rf"redo{_IT}", ("ctrl+y",)),
    "select_all": (r"select (?:all|everything)", ("ctrl+a",)),
    "save": (r"save (?:(?:the|this|my) )?(?:file|document)|save (?:this|it)", ("ctrl+s",)),
    "zoom_in": (rf"zoom in{_PAGE}", ("ctrl+=",)),
    "zoom_out": (rf"zoom out{_PAGE}", ("ctrl+-",)),
    "zoom_reset": (r"(?:reset (?:the )?zoom|(?:zoom )?actual size)", ("ctrl+0",)),
    "escape": (r"(?:press |hit )?(?:the )?escape(?: key)?", ("escape",)),
    "show_desktop": (r"show (?:me )?(?:the |my )?desktop", ("win+d",)),
    "mute": (rf"(?:un)?mute(?: (?:{_SOUND}|(?:the |my )?computer|it))?", ("mute",)),
    "louder": (
        rf"(?:turn )?(?:it |{_SOUND} )?up the {_SOUND}|turn {_SOUND} up|{_SOUND} up|turn it up|louder",
        ("volumeup",) * 5,
    ),
    "quieter": (
        rf"(?:turn )?(?:it |{_SOUND} )?down the {_SOUND}|turn {_SOUND} down|{_SOUND} down|turn it down|quieter",
        ("volumedown",) * 5,
    ),
}
_LITTLE = re.compile(r"(?:,? (?:a (?:little|bit|little bit)|slightly))$|^(?:a (?:little|bit|little bit)|slightly) ")
_LOT = re.compile(r" a lot$|^(?:a lot|much) ")
# "Open the second video" is something on the screen, not an app.
_ON_SCREEN = re.compile(
    r"\b(?:first|second|third|last|next|previous|video|post|tweet|result|link|e?mail|message|menu|page|file|article"
    r"|comments?|image|picture|photo|notifications?|chat|profile|bar|button|grid|numbers?)\b",
    re.I,
)
# One step is 2% of the volume.
_STEPS = {"little": 2, "lot": 15}

_MEDIA = {
    # "Play the song" is one on the page: the model's.
    "play_pause": rf"(?:pause|resume|unpause) {_TUNE}|play (?:the |my |some )?music|play pause",
    "next_song": r"(?:next|skip (?:the |this |that )?)(?: ?(?:the )?)?(?:song|track)",
    "last_song": r"(?:play )?(?:the )?previous (?:song|track)",
}
_MEDIA_KEYS = {"play_pause": 0xB3, "next_song": 0xB0, "last_song": 0xB1}
_WINDOWS = {"minimize": rf"minimi[sz]e{_WINDOW}", "maximize": rf"maximi[sz]e{_WINDOW}"}


@dataclass(frozen=True)
class Ask:
    kind: str
    keys: tuple[str, ...] = ()
    name: str = ""  # open: the app, folder or address

    @property
    def lines(self) -> list[str]:
        return ["open " + quote(self.name)] if self.name else [f"press {k}" for k in self.keys]

    @property
    def by_window(self) -> bool:
        return self.kind in _WINDOWS

    @property
    def by_media(self) -> bool:
        return self.kind in _MEDIA_KEYS


def command(text: str) -> Ask | None:
    """What a whole utterance asks for, or None: the model's."""
    t = " ".join(re.sub(r"[.!?,]+", " ", text.casefold()).split())
    t = _POLITE.sub("", t)
    for kinds in (_WINDOWS, _MEDIA):
        for kind, words in kinds.items():
            if re.fullmatch(words, t):
                return Ask(kind)
    size = "little" if _LITTLE.search(t) else "lot" if _LOT.search(t) else ""
    bare = (_LITTLE if size == "little" else _LOT).sub("", t) if size else t
    for kind, (words, keys) in _KEYS.items():
        if kind in ("louder", "quieter"):
            if re.fullmatch(words, bare):
                return Ask(kind, keys[:1] * _STEPS.get(size, len(keys)))
        elif re.fullmatch(words, t):
            return Ask(kind, keys)
    if m := re.match(r"(?:open|launch) ", t):
        # Quotes and the address come from the words as they were heard.
        said = re.sub(r"^(\W*(?:\w+ )*?)launch ", r"\1open ", text.strip(), flags=re.I) if m[0] != "open " else text
        intent = instant.match(said, platform="windows")
        if intent is not None and intent.kind == "open" and not _ON_SCREEN.search(intent.text):
            return Ask("open", name=intent.text)
    return None


class Hand(Protocol):
    def media(self, key: int) -> None: ...

    def window(self, how: str) -> bool:
        """Minimize or maximize the window in front. False: it did not."""
        ...

    def front(self) -> tuple[int, str]:
        """The window in front and its title, without what counts up in it."""
        ...


class WindowsHand:
    """Only built on Windows, and only for a command that needs it."""

    _SW = {"minimize": 6, "maximize": 3}
    # The desktop and the taskbar are windows too.
    _SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}

    def __init__(self):
        import ctypes

        self._c = ctypes
        self.user32 = ctypes.WinDLL("user32")
        self.user32.GetForegroundWindow.restype = ctypes.c_void_p
        for f in ("IsIconic", "IsZoomed"):
            getattr(self.user32, f).argtypes = [ctypes.c_void_p]
        self.user32.ShowWindowAsync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.user32.GetWindowTextW.argtypes = self.user32.GetClassNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]

    def media(self, key: int) -> None:
        from ..act.windows import KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, WindowsBackend, _key_input

        down = _key_input(key, flags=KEYEVENTF_EXTENDEDKEY)
        WindowsBackend()._dispatch([down, _key_input(key, flags=KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP)])

    def front(self) -> tuple[int, str]:
        h = self.user32.GetForegroundWindow() or 0
        title = self._c.create_unicode_buffer(256)
        if h:
            self.user32.GetWindowTextW(h, title, 256)
        return h, re.sub(r"[\W\d_]+", " ", title.value).strip()

    def window(self, how: str) -> bool:
        import time

        h = self.user32.GetForegroundWindow()
        name = self._c.create_unicode_buffer(64)
        if not h or not self.user32.GetClassNameW(h, name, 64) or name.value in self._SHELL:
            return False
        self.user32.ShowWindowAsync(h, self._SW[how])
        done = self.user32.IsIconic if how == "minimize" else self.user32.IsZoomed
        for _ in range(10):
            if done(h):
                return True
            time.sleep(0.03)
        return False


def hand() -> Hand | None:
    return WindowsHand() if sys.platform == "win32" else None
