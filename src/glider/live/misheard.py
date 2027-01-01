"""Names that were heard a little wrong: "click seddings" where the page has
"Settings". Short words and numbers must be as they are, and so must the ends
of a word: "subscribe" is not "subscribed". The Windows client has the same
rules for apps and headings (`near.rs`)."""

from __future__ import annotations

import re

_SOUNDS = str.maketrans("bdgcqzv", "ptkkksf")


def _sound(word: str) -> str:
    """t and d, p and b, k and g, s and z, f and v are one."""
    return re.sub(r"(.)\1+", r"\1", word.replace("ph", "f").translate(_SOUNDS))


def _one_off(a: str, b: str) -> bool:
    """At most one letter changed, added or left out."""
    a, b = sorted((a, b), key=len)
    if len(b) - len(a) > 1:
        return False
    same = next((i for i, c in enumerate(a) if c != b[i]), len(a))
    return same == len(a) or a[same + (len(a) == len(b)) :] == b[same + 1 :]


def _word(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) < 5 or re.search(r"\d", a + b):
        return False
    if a.startswith(b) or b.startswith(a) or a.endswith(b) or b.endswith(a):
        return False
    return _one_off(a, b) or _sound(a) == _sound(b)


def name(a: str, b: str) -> bool:
    """Whether `a` and `b` can be one name, heard wrong."""
    x, y = (re.findall(r"\w+", t.casefold()) for t in (a, b))
    return bool(x) and ("".join(x) == "".join(y) or len(x) == len(y) and all(map(_word, x, y)))


def only(said: str, names: list[str]) -> str | None:
    """The one of `names` that `said` can be. None: none, or more than one."""
    fits = {n for n in names if name(said, n)}
    return fits.pop() if len(fits) == 1 else None
