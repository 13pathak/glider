"""Open windows and browser tabs by name: "switch to Word", "go to the Gmail
tab", "close the YouTube tab".

On 1 Jan 2027 all of these still waited for the online model, which had to find
the taskbar button first. Glider never guesses between two: it asks. "Close
this window" is not here, as it can mean a pop-up on the page: the model's.
Titles stay on this computer: not in the reports, not sent to the model."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import Any, Protocol

from .. import instant
from . import misheard
from .everyday import _POLITE
from .numbers import WORDS

ASK_S = 20.0  # "two" answers the question this long
MOST = 4  # more than this many are not read out

_GO = r"(?:switch|go|move|change)(?: back| over)? to"
_THE = r"(?:the |my )?(?P<name>.+?)"
# Only "switch to" and "close" do without "window" or "tab": "go to YouTube"
# may be the website.
_ASKS = [
    (False, re.compile(rf"(?:{_GO}|open) {_THE} (?P<what>tab)")),
    (False, re.compile(rf"{_GO} {_THE} (?P<what>window|app)")),
    (False, re.compile(rf"switch(?: back| over)? to {_THE}")),
    (True, re.compile(rf"close {_THE} (?P<what>tab|window|app)")),
    (True, re.compile(rf"(?:close|quit|exit) {_THE}")),
]
# No names: which one is meant is on the screen, or it is more than one.
_NOT_A_NAME = re.compile(
    r"(?:it|this|that|these|those|all|every\w*|any\w*|both|other|another|new|next|last|previous|first|second|third"
    r"|left|right|current|the|my|a|an|one|tabs?|windows?|apps?|desktops?|numbers?|grid)\b"
    r"|.*\b(?:and|then|tabs|windows|apps)\b"
)
LINE = re.compile(r'switch to\s+(?:"([^"]+)"|([^"\s].*))', re.I)
_ORDER = {w: i + 1 for i, w in enumerate("first second third fourth".split())}
_CHOICE = re.compile(
    rf"(?:(?:the|number|window|tab) )*(?P<n>{'|'.join([*list(WORDS)[:MOST], *_ORDER])}|[1-{MOST}])(?: (?:one|window|tab))?"
)
_SOUNDS = {"won": "one", "to": "two", "too": "two", "tree": "three", "free": "three", "for": "four"}

# What people call a program whose file is named otherwise.
_CALLED = {
    "winword": "Microsoft Word", "excel": "Microsoft Excel", "powerpnt": "Microsoft PowerPoint", "olk": "Outlook",
    "chrome": "Google Chrome browser", "msedge": "Microsoft Edge browser", "firefox": "Mozilla Firefox browser",
    "brave": "Brave browser", "opera": "Opera browser", "code": "Visual Studio Code", "devenv": "Visual Studio",
    "explorer": "File Explorer", "mspaint": "Paint", "taskmgr": "Task Manager", "cmd": "Command Prompt",
    "wmplayer": "Windows Media Player", "vlc": "VLC media player",
}  # fmt: skip
_STORE = "applicationframehost"  # the window of a Store app: only its title names it


@dataclass(frozen=True)
class Ask:
    name: str
    what: str = ""  # window | tab | "" when not said
    close: bool = False
    pick: int = 0  # the answer to "which one?", from 1


def command(text: str) -> Ask | None:
    """What a whole utterance asks for, or None: the model's."""
    t = " ".join(re.sub(r"[.!?,]+(?=\s|$)", " ", text.casefold()).split())
    t = _POLITE.sub("", t)
    for close, words in _ASKS:
        if m := words.fullmatch(t):
            if _NOT_A_NAME.match(m["name"]) or len(m["name"].split()) > 6:
                return None
            what = m.groupdict().get("what") or ""
            return Ask(m["name"], "window" if what == "app" else what, close)
    return None


def line(text: str) -> Ask | None:
    """The model's line: switch to "Word"."""
    m = LINE.fullmatch(text.strip())
    name = (m[1] or m[2]).strip() if m else ""
    return Ask(name) if name else None


def choice(text: str, of: int) -> int | None:
    """Which of `of` read out the user picks: "two", "the second one"."""
    t = " ".join(re.sub(r"[.!?,]+", " ", text.casefold()).split())
    m = _CHOICE.fullmatch(_SOUNDS.get(t, t))
    n = (WORDS.get(m["n"]) or _ORDER.get(m["n"]) or int(m["n"])) if m else 0
    return n if 0 < n <= of else None


@dataclass(frozen=True)
class Open:
    """A window, or a tab of the browser in front (`row`: its control)."""

    title: str
    handle: int = 0
    exe: str = ""  # its file, without ".exe"
    front: bool = False
    row: dict[str, Any] | None = field(default=None, compare=False)
    at: tuple[int, int] = field(default=(0, 0), compare=False)  # a tab: where to click

    @property
    def program(self) -> str:
        stem = re.sub(r"(?:32|64)$", "", self.exe.casefold())
        return self.title if stem == _STORE else _CALLED.get(stem, self.exe)

    @property
    def browser(self) -> bool:
        return instant.is_browser(self.exe) or "browser" in self.program


@dataclass(frozen=True)
class Which:
    """Asked: which of these?"""

    when: float
    ask: Ask
    of: list[Open]


def _words(name: str) -> list[str]:
    """ "WhatsApp" is heard as one word and as two."""
    return re.findall(r"\w+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).casefold())


def fits(said: str, name: str, near: bool = False) -> bool:
    """Every word said is in the name. `near`: it was heard a little wrong."""
    want, have = _words(said), _words(name)
    have += re.findall(r"\w+", name.casefold())
    if not want:
        return False
    if near:
        return all(any(misheard.name(w, h) for h in have) for w in want)
    return all(w in have for w in want) or "".join(want) in have


def find(ask: Ask, windows: list[Open], tabs: list[Open]) -> list[Open]:
    """All that `ask` can mean: none is the model's, more than one a question.
    A program's name goes before a title, so "Word" is not a page about words."""
    for near in (False, True):
        by_program = [w for w in windows if fits(ask.name, w.program, near)]
        by_title = [w for w in windows if fits(ask.name, w.title, near)]
        by_tab = [t for t in tabs if fits(ask.name, t.title, near)]
        if ask.close:
            # A browser's title is the page it shows: closing the window would
            # close every other tab with it.
            pages = [w for w in by_title if not w.browser]
            return by_tab if ask.what == "tab" else by_program or (pages if ask.what else [])
        if ask.what == "tab":
            got = by_tab or [w for w in by_title if w.browser]
        else:
            got = by_program or ([] if ask.what else by_tab) or by_title
        if len(got) > 1:
            got = [w for w in got if not w.front] or got  # there already: another one is meant
        if got:
            return got if not near or len(got) == 1 else []
    return []


def question(ask: Ask, of: list[Open]) -> str:
    kind = "tabs" if all(o.row is not None for o in of) else "windows"
    if len(of) > MOST:
        return f"{len(of)} {kind} have that name. Say more of the title."
    # The bubble beside the pointer holds 220 characters (pointer.rs), on one line.
    shown = [o.title if len(o.title) <= 38 else o.title[:37].rstrip() + "…" for o in of]
    listed = "; ".join(f"{i}: {t}" for i, t in enumerate(shown, 1))
    return f"{'Close which' if ask.close else 'Which'} one? Say its number. {listed}"


class Hand(Protocol):
    def windows(self) -> list[Open]:
        """What Alt+Tab shows on this desktop, the front one first."""
        ...

    def show(self, handle: int) -> bool:
        """Bring it to the front. False: Windows kept another one there."""
        ...

    def close(self, handle: int) -> None:
        """Ask it to close, as its X does: it may ask to save first."""
        ...

    def closed(self, handle: int) -> bool:
        """Whether it has gone, after a short wait."""
        ...


class WindowsHand:
    """Only built on Windows, and only for a command that needs it."""

    _SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
    _EXSTYLE, _TOOL, _APP, _NO_FOCUS = -20, 0x80, 0x40000, 0x08000000
    _OWNER, _ROOT_OWNER, _CLOAKED, _RESTORE, _WM_CLOSE = 4, 3, 14, 9, 0x10

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w

        self._c, self._w = ctypes, w
        u = self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        k = self.kernel32 = ctypes.WinDLL("kernel32")
        self.dwm = ctypes.WinDLL("dwmapi")
        self._each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        for f, takes, gives in (
            (u.EnumWindows, [self._each, w.LPARAM], w.BOOL),
            (u.GetForegroundWindow, [], w.HWND),
            (u.SetForegroundWindow, [w.HWND], w.BOOL),
            (u.ShowWindowAsync, [w.HWND, ctypes.c_int], w.BOOL),
            (u.IsIconic, [w.HWND], w.BOOL),
            (u.IsWindow, [w.HWND], w.BOOL),
            (u.IsWindowVisible, [w.HWND], w.BOOL),
            (u.GetWindow, [w.HWND, w.UINT], w.HWND),
            (u.GetAncestor, [w.HWND, w.UINT], w.HWND),
            (u.GetWindowLongW, [w.HWND, ctypes.c_int], w.LONG),
            (u.GetWindowTextW, [w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
            (u.GetClassNameW, [w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
            (u.GetWindowThreadProcessId, [w.HWND, ctypes.POINTER(w.DWORD)], w.DWORD),
            (u.PostMessageW, [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL),
            (k.OpenProcess, [w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
            (k.CloseHandle, [w.HANDLE], w.BOOL),
            (k.QueryFullProcessImageNameW, [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)], w.BOOL),
            (self.dwm.DwmGetWindowAttribute, [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD], ctypes.c_long),
        ):
            f.argtypes, f.restype = takes, gives

    def _text(self, read, h: int) -> str:
        buf = self._c.create_unicode_buffer(512)
        read(h, buf, 512)
        return buf.value.strip()

    def _listed(self, h: int) -> bool:
        u = self.user32
        if not u.IsWindowVisible(h):
            return False
        style = u.GetWindowLongW(h, self._EXSTYLE)
        if not style & self._APP:
            owner = u.GetWindow(h, self._OWNER)
            if style & (self._TOOL | self._NO_FOCUS) or owner and u.IsWindowVisible(owner):
                return False
        # Shown, but not here: on another desktop, or a Store app that sleeps.
        cloaked = self._w.DWORD()
        self.dwm.DwmGetWindowAttribute(h, self._CLOAKED, self._c.byref(cloaked), 4)
        return not cloaked.value and self._text(u.GetClassNameW, h) not in self._SHELL

    def _exe(self, h: int) -> str:
        pid, size, path = self._w.DWORD(), self._w.DWORD(1024), self._c.create_unicode_buffer(1024)
        self.user32.GetWindowThreadProcessId(h, self._c.byref(pid))
        process = self.kernel32.OpenProcess(0x1000, False, pid.value)  # its name only
        if not process:
            return ""
        try:
            ok = self.kernel32.QueryFullProcessImageNameW(process, 0, path, self._c.byref(size))
        finally:
            self.kernel32.CloseHandle(process)
        return re.sub(r"\.exe$", "", path.value.rpartition("\\")[2], flags=re.I) if ok else ""

    def windows(self) -> list[Open]:
        handles: list[int] = []
        each = self._each(lambda h, _: bool(handles.append(h)) or True)
        self.user32.EnumWindows(each, 0)
        front = self.user32.GetForegroundWindow()
        out = []
        for h in handles:
            if self._listed(h) and (title := self._text(self.user32.GetWindowTextW, h)):
                out.append(Open(title, h, self._exe(h), h == front))
        return out

    def _in_front(self, h: int) -> bool:
        """Itself, or a dialog of its own."""
        front = self.user32.GetForegroundWindow()
        return bool(front) and h in (front, self.user32.GetAncestor(front, self._ROOT_OWNER))

    def show(self, handle: int) -> bool:
        import time

        from ..act.windows import MOUSEEVENTF_MOVE, WindowsBackend, _mouse_input

        if self.user32.IsIconic(handle):
            self.user32.ShowWindowAsync(handle, self._RESTORE)
        for _ in range(3):
            if self._in_front(handle):
                return True
            # Windows lets the program with the last input choose the front
            # window. This input moves nothing.
            WindowsBackend()._dispatch([_mouse_input(MOUSEEVENTF_MOVE)])
            self.user32.SetForegroundWindow(handle)
            for _ in range(5):
                if self._in_front(handle):
                    return True
                time.sleep(0.03)
        return False

    def close(self, handle: int) -> None:
        if not self.user32.PostMessageW(handle, self._WM_CLOSE, 0, 0):
            raise OSError("the window did not take it")

    def closed(self, handle: int) -> bool:
        import time

        for _ in range(30):
            if not self.user32.IsWindow(handle) or not self.user32.IsWindowVisible(handle):
                return True
            time.sleep(0.1)
        return False


def hand() -> Hand | None:
    return WindowsHand() if sys.platform == "win32" else None
