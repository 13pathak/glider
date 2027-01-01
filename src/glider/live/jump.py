""" "Jump to refund policy": the page scrolls to those words, wherever on it
they are. A heading with them comes first; said again, it goes to the next
place. Only the page scrolls: nothing is clicked, typed or selected."""

from __future__ import annotations

import re
from dataclasses import dataclass

AGAIN_S = 60.0  # the same words again within this go on to the next place
WORDS = 8  # more is a request, not words on a page

_POLITE = re.compile(r"^(?:(?:please|glider|hey|now|ok|okay|and|just|can you|could you) )+|(?: (?:please|now))+$")
_PART = r"(?:section|part|heading|chapter|paragraph)"
_ASKS = tuple(
    re.compile(p)
    for p in (
        rf"(?:jump|skip|scroll(?: down| up)?)(?: me)?(?: down| up)? to (?:the )?{_PART} (?:about|on|called|named) (.+)",
        rf"(?:go|take me|bring me) to (?:the )?{_PART} (?:about|on|called|named) (.+)",
        rf"(?:jump|skip|scroll(?: down| up)?)(?: me)?(?: down| up)? to (?:where it says )?(?:the )?(.+?)(?: {_PART})?",
        rf"(?:go|take me|bring me) to (?:the )?(.+?) {_PART}",
        r"(?:go|take me|bring me|find|show me)(?: to)? where it says (.+)",
        r"find (?:the words? )?(.+?) (?:on|in) (?:this|the) (?:page|article|document)",
    )
)
# A place that scrolling, tabs, numbers or a click have, or one that only the
# screen can settle.
_OTHER = re.compile(
    r"^(?:(?:very |page )?(?:top|bottom|end|start|beginning|middle)(?: of .*)?|it|that|this|there|here|them|a|an|the"
    r"|(?:the )?(?:left|right|side)|(?:page|line|slide|step|number) (?:\d+|one|two|three|four|five|six|seven|eight|nine|ten))$"
    r"|^(?:the )?(?:\d+(?:st|nd|rd|th)|first|second|third|fourth|fifth|last|next|previous|other)\b"
    r"|\b(?:tabs?|desktop|window|app|website|browser)\b|^\d+$|\w\.\w",
)
LINE = re.compile(r"""^jump\s+(?:to\s+)?@?(?:"([^"]+)"|'([^']+)')\s*$""", re.I)


@dataclass(frozen=True)
class Ask:
    words: str


def command(text: str) -> Ask | None:
    """What a whole utterance asks for, or None: not a jump."""
    t = " ".join(re.sub(r"[!?,\"“”]+|\.(?!\w)", " ", text.casefold()).split())
    t = _POLITE.sub("", t)
    for asks in _ASKS:
        if m := asks.fullmatch(t):
            words = m[1].strip()
            if (
                _OTHER.search(words)
                or len(words.split()) > WORDS
                or re.search(r" (?:and|then) (?:click|open|type)\b", words)
            ):
                return None
            return Ask(words)
    return None


def line(text: str) -> Ask | None:
    """The model's line: jump "refund policy"."""
    m = LINE.match(text.strip())
    return Ask((m[1] or m[2]).strip()) if m and (m[1] or m[2]).strip() else None
