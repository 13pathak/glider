"""Screenshots: "take a screenshot", or a part of a page, "from here to
<words>".

Glider had no way to take one and said so (23 Dec 2026). They are taken here,
at the screen's own size, not from the smaller frames the model sees. Windows
leaves Glider's pointer and numbers out of them. A file in Pictures >
Screenshots and a copy on the clipboard, as Win+PrtSc does; nothing is sent."""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

CURSOR = "cursor"
_ASK = re.compile(
    r"(?:(?:please|glider|now|ok|okay|can you|could you) )*"
    r"(?:(?:take|grab|capture|get|make|save) )?(?:a |the |another |one more )?"
    r"(?:(?:full|whole|entire) (?:screen |page )?)?"
    r"(?:screen ?shots?|screen ?grab|snap ?shot)"
    r"(?: of (?:the |my |this )?(?:(?:full|whole|entire) )?(?:screen|desktop|page))?"
    r"(?: (?:please|now))*"
)
_CAPTURE = re.compile(
    r"(?:(?:please|glider|now|ok|okay) )*capture (?:the |my )?(?:(?:full|whole|entire) )?screen(?: please)?"
)
_END = r"""(?:(?:the )?(?:(?:mouse )?(?:cursor|pointer)|here|there)|@?(?:"[^"\n]{1,200}"|'[^\n]{1,200}?'))"""
_CURLY = str.maketrans({"\u201c": '"', "\u201d": '"'})
_LINE = re.compile(rf"(?:take )?screenshot(?: from (?P<a>{_END}))?(?: to (?P<b>{_END}))?\s*[.]?", re.I)
# A gap between columns, never one between words: this part of the width.
GUTTER = 1 / 80
SAME = 14  # a line of pixels this even, of 255, is empty
PAD, PAD_LINES = 12, 5  # beside the column; above and below, less than the space between lines
# From a point in a line of text up to that line's top, at most.
LINE_UP = 1 / 18


@dataclass(frozen=True)
class Ask:
    """The whole screen, or from one end to the other: CURSOR or words."""

    start: str | None = None
    end: str | None = None

    @property
    def line(self) -> str:
        if self.end is None:
            return "screenshot"
        q = lambda e: e if e == CURSOR else f'"{e}"'  # noqa: E731
        return f"screenshot from {q(self.start or CURSOR)} to {q(self.end)}"


def command(text: str) -> Ask | None:
    """The screenshot a whole utterance asks for. A part of the page is the
    model's: it reads the words off the screen, whatever was heard."""
    t = " ".join(re.sub(r"[.!?,]+", " ", text.casefold()).split())
    return Ask() if _ASK.fullmatch(t) or _CAPTURE.fullmatch(t) else None


def line(text: str) -> Ask | None:
    """The model's line for it."""
    m = _LINE.fullmatch(text.strip().translate(_CURLY))
    if not m or bool(m["a"]) and not m["b"]:
        return None

    def end(e: str | None) -> str | None:
        e = (e or "").lstrip("@")
        return e[1:-1] if e[:1] in ("'", '"') else CURSOR if e else None

    return Ask(end(m["a"]) or CURSOR, end(m["b"])) if m["b"] else Ask()


def part(img, first: tuple[int, int, int, int], last: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """The box (left, top, right, bottom) from `first` to `last` (boxes in
    `img`; a cursor is one without a size), as wide as the column they are in:
    lines are never cut, and what stands beside the column is left out."""
    import numpy as np

    if first[1] > last[3]:
        first, last = last, first
    w, h = img.size
    px = np.asarray(img.convert("L")).astype("int16")
    top = max(0, min((first[1] + first[3]) // 2, last[1]))
    bottom = min(h, max(last[3], first[3], top + 1))
    # A little more than the lines: a solid shape as high as one is no gap.
    empty = np.ptp(px[max(0, top - 6) : bottom + 6], axis=0) <= SAME
    gap = max(8, round(w * GUTTER))

    def edge(x: int, step: int) -> int:
        run = 0
        while 0 <= x < w:
            run = run + 1 if empty[x] else 0
            if run >= gap:
                return x - step * run
            x += step
        return max(0, min(w - 1, x))

    at = lambda x: min(max(int(x), 0), w - 1)  # noqa: E731
    left = edge(at(min(first[0], last[0])), -1)
    right = edge(at(max(first[2], last[2])), 1)
    # Up to the top of the line the first end is in.
    limit = max(0, top - round(h * LINE_UP))
    up = top
    while up > limit and np.ptp(px[up, left : right + 1]) > SAME:
        up -= 1
    if up == limit:
        up = min(first[1], top)  # no empty line above: a picture, perhaps
    low = min(h - 1, bottom)
    return max(0, left - PAD), max(0, min(up, first[1]) - PAD_LINES), min(w, right + 1 + PAD), min(h, low + PAD_LINES)


def cursor() -> tuple[int, int] | None:
    """The user's mouse, in the screen's own pixels."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    u, p = ctypes.WinDLL("user32"), wintypes.POINT()
    u.SetThreadDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
    u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    was = u.SetThreadDpiAwarenessContext(-4)
    try:
        return (p.x, p.y) if u.GetCursorPos(ctypes.byref(p)) else None
    finally:
        if was:
            u.SetThreadDpiAwarenessContext(was)


def grab(rect: tuple[int, int, int, int]):
    """The screen's pixels in `rect` (left, top, right, bottom)."""
    from PIL import ImageGrab

    return ImageGrab.grab(rect, all_screens=True).convert("RGB")


def folder() -> Path:
    """Where Windows keeps screenshots, wherever the user moved that."""
    usual = Path.home() / "Pictures" / "Screenshots"
    if sys.platform != "win32":
        return usual
    import ctypes
    import uuid

    known = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("b7bede81-df94-4682-a7d8-57a52620b86f").bytes_le)
    out = ctypes.c_wchar_p()
    if ctypes.WinDLL("shell32").SHGetKnownFolderPath(ctypes.byref(known), 0, None, ctypes.byref(out)) == 0:
        try:
            return Path(out.value)
        finally:
            ctypes.WinDLL("ole32").CoTaskMemFree(out)
    return usual


def save(img, where: Path | None = None) -> Path:
    """A new file; nothing is written over."""
    where = where or folder()
    where.mkdir(parents=True, exist_ok=True)
    name = time.strftime("Screenshot %Y-%m-%d %H%M%S")
    for n in range(1, 100):
        path = where / (f"{name}.png" if n == 1 else f"{name} ({n}).png")
        try:
            with path.open("xb") as f:
                img.save(f, "PNG")
        except FileExistsError:
            continue
        if path.stat().st_size:
            return path
        break
    raise OSError("the file is empty")


def copy(img) -> bool:
    """On the clipboard, as a picture. The file is there if this fails."""
    import ctypes
    import io
    from ctypes import wintypes

    bmp = io.BytesIO()
    img.save(bmp, "BMP")
    data = bmp.getvalue()[14:]  # without the file's own header: CF_DIB
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    k.GlobalAlloc.argtypes, k.GlobalAlloc.restype = (wintypes.UINT, ctypes.c_size_t), ctypes.c_void_p
    k.GlobalLock.argtypes, k.GlobalLock.restype = (ctypes.c_void_p,), ctypes.c_void_p
    k.GlobalUnlock.argtypes = k.GlobalFree.argtypes = (ctypes.c_void_p,)
    u.SetClipboardData.argtypes, u.SetClipboardData.restype = (wintypes.UINT, ctypes.c_void_p), ctypes.c_void_p
    u.OpenClipboard.argtypes = (ctypes.c_void_p,)
    for _ in range(10):  # another program may have it open
        if u.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return False
    try:
        mem = k.GlobalAlloc(0x0002, len(data))
        if not mem:
            return False
        ctypes.memmove(k.GlobalLock(mem), data, len(data))
        k.GlobalUnlock(mem)
        u.EmptyClipboard()
        if u.SetClipboardData(8, mem):
            return True  # Windows owns the memory now
        k.GlobalFree(mem)
        return False
    finally:
        u.CloseClipboard()


def take(display: tuple[int, int, int, int], ends=None) -> Path:
    """`display` (left, top, right, bottom), or the part of it between
    `ends`, two boxes in its own pixels. Saved and copied."""
    img = grab(display)
    if ends is not None:
        img = img.crop(part(img, *ends))
    path = save(img)
    copy(img)
    return path
