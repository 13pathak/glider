"""The browser's tabs: "new tab", "next tab", "close this tab", "tab three".

On 25 Dec 2026 eleven of these waited 1.4 to 1.9 s for the online model. Only a
whole utterance counts, and only with a browser in front; "close the tab with
the video" is the model's."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .. import instant
from .numbers import WORDS

_POLITE = re.compile(r"^(?:(?:please|glider|hey|now|ok|okay|and|just|can you|could you) )+|(?: (?:please|now))+$")
# "Open the tab in the left": the one beside this one.
_SIDE = (
    r"(?:go|switch|move|open)(?: to)? (?:the )?"
    r"(?:tab (?:(?:in|on|to|at) (?:the |my )?|next to (?:the )?){0}(?: side)?|{0} tab)"
)
_THIS = r"(?:(?:the|this|that|my) )?(?:current )?"
_KINDS = {
    "new": r"(?:(?:open|make|start) )?(?:a |another )?new tab|open (?:a|another) tab",
    "close": rf"close {_THIS}tab",
    "next": r"(?:(?:go|switch|move) to )?(?:the )?next tab|" + _SIDE.format("right"),
    "previous": r"(?:(?:go|switch|move)(?: back)? to )?(?:the )?prev(?:ious)? tab|" + _SIDE.format("left"),
    "reopen": r"(?:reopen|restore|bring back) (?:the |that |my )?(?:last |closed |last closed )?tab",
}
_NTH = re.compile(rf"(?:(?:go|switch|move) to )?(?:the )?tab (?:number )?(?P<n>[1-8]|{'|'.join(list(WORDS)[:8])})")
_KEYS = {"new": "ctrl+t", "close": "ctrl+w", "next": "ctrl+tab", "previous": "ctrl+shift+tab", "reopen": "ctrl+shift+t"}


@dataclass(frozen=True)
class Ask:
    kind: str  # new | close | next | previous | reopen | nth | navigation
    keys: str

    @property
    def line(self) -> str:
        return f"press {self.keys}"


def command(text: str) -> Ask | None:
    t = " ".join(re.sub(r"[.!?,]+", " ", text.casefold()).split())
    t = _POLITE.sub("", t)
    for kind, words in _KINDS.items():
        if re.fullmatch(words, t):
            return Ask(kind, _KEYS[kind])
    if m := _NTH.fullmatch(t):
        return Ask("nth", f"ctrl+{WORDS.get(m['n']) or int(m['n'])}")
    if shortcut := instant.browser_shortcut(text):
        return Ask("navigation", "+".join(shortcut.keys).replace("control+", "ctrl+"))
    return None
