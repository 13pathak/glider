"""Never ask, with one guardrail: what cannot be taken back happens only when
the user said it. "Send it" sends. A click that the model or a name match put
on "Send", "Delete" or "Pay" without a word of that from the user does not
run: the control gets a number, and the user says it or not."""

from __future__ import annotations

import re

from ..decide.local import BACKS_OUT, normalize, risky
from ..safety.gate import SMOOTH_ACTION_ROLES, smooth_risky

# What people say for each kind of act that cannot be taken back. A control's
# name and the user's words must fall in the same one.
KINDS = {
    "send": r"send|sent|submit|repl(?:y|ies)|respond|post|tweet|publish|forward|share|text|tell"
    r"|(?<=^)(?:message|email|mail|dm|whatsapp)",  # "message Ann ...", not "write a message"
    "delete": r"delet|remov|eras|trash|discard|clear|empty|uninstall|bin\b|get rid",
    "pay": r"pay|paid|buy|bought|purchas|check ?out|order|transfer|donat|wire",
    "leave": r"unsubscrib|cancel|end (?:my|the) (?:plan|subscription|membership)",
}
_KIND = {k: re.compile(rf"\b(?:{v})", re.I | re.M) for k, v in KINDS.items()}
_ENTER = re.compile(r"\b(?:enter|return|submit|search|go|new line)\b", re.I)


def name_of(el: dict) -> str:
    return next((str(el[k]) for k in ("title", "label", "placeholder") if el.get(k)), "")


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", normalize(text))


def covers(said: str, name: str) -> bool:
    """The user's words ask for a control with this name."""
    kinds = [r for r in _KIND.values() if r.search(name)]
    if any(r.search(said) for r in kinds):
        return True
    heard, own = _words(said), _words(name)
    n = len(own)
    return bool(own) and n < 6 and any(heard[i : i + n] == own for i in range(len(heard) - n + 1))


def unsaid(el: dict | None, said: str) -> str | None:
    """The name of a control whose press cannot be taken back and that the
    user's words did not ask for; None when it may be pressed."""
    if not el or str(el.get("role") or "") not in SMOOTH_ACTION_ROLES:
        return None
    name, dialog = name_of(el), str(el.get("dialog") or "")
    if smooth_risky(name):
        return None if covers(said, name) else name
    if dialog and risky(dialog) and not BACKS_OUT.match(name):
        # "OK" under "Delete 3 files?": deleting was asked for, or the button was.
        return None if covers(said, dialog) or covers(said, name) else f"{name} ({dialog[:60]})"
    return None


def unsaid_key(keys: str, said: str, focus: dict | None) -> str | None:
    """The same for a key: Delete, or a Return that sends what was typed."""
    from ..safety.gate import smooth_return_may_send

    k = keys.replace(" ", "").lower()
    if k in ("delete", "shift+delete"):
        return None if _KIND["delete"].search(said) else "delete"
    sends = k in ("ctrl+enter", "ctrl+return", "cmd+enter", "cmd+return")
    if not sends and k in ("enter", "return") and focus is not None:
        sends = smooth_return_may_send(focus) and bool(focus.get("title"))
    if sends and not (_KIND["send"].search(said) or _ENTER.search(said)):
        return "send"
    return None
