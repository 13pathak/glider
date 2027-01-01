"""A short timeline of each session, for the user's own private report repo.

Off unless the user turns it on (`glider reports on`, reports.py). It holds
what was heard, which kind of step Glider took, whether it worked and how long
it took, so that somebody reading it later can see "go back" right after a
click and ask why.

What never gets in, however the rest of Glider changes:

- API keys, typed text, window titles, the names of controls and error texts.
  Events come through an allow list of names and fields (`FIELDS`), so a new
  field in a log line elsewhere is dropped here until it is added on purpose.
- Dictation. People speak what they want typed ("type dear Ann ..."), so an
  utterance is cut after such a verb, and `clean` looks at the whole part
  again before it is sealed: words around a `type` step keep only the names of
  ordinary controls and commands (`VOCABULARY`), the rest is counted.
- Words read off a page. "Select ..." is said with the page's own words: they
  are counted, here and in the other transcript of the same moment.
- Talk in the room. Commands are English: what is written in another script was
  said to somebody else, and is counted only, with what the PC made of it.

A part is written as `<name>.raw` while its session runs and becomes
`<name>.jsonl` when it is sealed. Only sealed parts are ever sent.
"""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__
from .clock import SessionClock
from .commands import VERB_ALIASES, VERBS
from .redact import redact

FOLDER = "reports"
NAME = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}\.jsonl")
MAX_EVENTS = 20_000  # one part; a session that never ends stops writing here
MAX_HEARD = 400  # characters of one utterance

# ------------------------------------------------------------------- events
_TOOL = "name ms after_voice_ms after_vad_end_ms ok sent_frame_age_ms fail repeat repeat_count finds verbs keys"
_HERE = "by ok after_start_ms first_ms kind how end fail kept part mouse s words"
_ACT = "turn index command verdict asked risk risk_ms risk_backend check_ms refocus_ms failed clocks"
FIELDS: dict[str, frozenset[str]] = {
    name: frozenset(fields.split())
    for name, fields in {
        "live_tool": _TOOL,
        "live_scroll": _HERE,
        "live_glide": _HERE,
        "live_glided": _HERE,
        "live_shot": _HERE,
        "live_desktop": _HERE,
        "live_unused": _HERE,
        "live_number": _HERE,
        "live_tags": "reads ms slowest_ms s",
        "live_tab": _HERE,
        "live_everyday": _HERE,
        "live_jump": _HERE,
        "live_window": _HERE,
        "live_wait": _HERE,
        "live_click": _HERE,
        "live_cursor": _HERE,
        "live_act": "fresh_ms run_ms",
        "live_state": "on provider failed",
        "timing": _ACT,
        "task_start": "mode instant",
        "run_done": "status turns commands",
        "stt_early": "wait_ms",
        "error": "code",
        "decision_error": "",
        "type_too_long": "",
        "private_refused": "",
        "background_refused": "",
        "guide_refused": "",
        "draw_refused": "",
    }.items()
}
# A word, a model name, a key combination: never a sentence.
_TOKEN = re.compile(r"[A-Za-z0-9_:+./-]{1,60}")
_TYPING = {"type", "write", "el_type"}
_KNOWN_VERBS = VERBS | set(VERB_ALIASES) | {"el_press", "el_type", "el_focus"}


def _verb(line: object) -> str:
    word = str(line).split(maxsplit=1)[0].lower() if str(line).strip() else ""
    return word if word in _KNOWN_VERBS else "other"


def _shortcut(key: object) -> bool:
    """ "ctrl+t" and "enter" say what was done; "a" and "shift+h" are typing."""
    *held, last = str(key).split("+")
    return len(last) > 1 or any(k not in ("shift", "") for k in held)


def _value(v: Any) -> Any:
    """`v` with every string that is not a single plain token dropped."""
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v if _TOKEN.fullmatch(v) else None
    if isinstance(v, dict):
        return {k: _value(x) for k, x in v.items() if isinstance(k, str) and _TOKEN.fullmatch(k)}
    if isinstance(v, (list, tuple)):
        return [_value(x) for x in v][:16]
    return None


def allowed(type_: str, fields: dict[str, Any]) -> dict[str, Any] | None:
    """The part of an event that may be kept; None drops the event."""
    names = FIELDS.get(type_)
    if names is None:
        return None
    fields = dict(fields)
    if type_ == "timing":
        extra = fields.pop("extra", None) or {}
        fields = {**{k: v for k, v in extra.items() if k in names}, **fields}
        fields["failed"] = bool(extra.get("error"))
        fields["command"] = _verb(fields.get("command", ""))
    if "verbs" in fields:
        fields["verbs"] = [_verb(v) for v in fields["verbs"]]
    if "keys" in fields:
        fields["keys"] = [k for k in fields["keys"] if _shortcut(k)]
    out = {k: _value(v) for k, v in fields.items() if k in names}
    return {k: v for k, v in out.items() if v is not None and v != []}


def _types(rec: dict) -> bool:
    verbs = rec.get("verbs") or [rec.get("command")]
    return rec["type"] in ("live_tool", "timing") and any(v in _TYPING for v in verbs)


# -------------------------------------------------------------------- words
_WORD = re.compile(r"\[[^\]]*\]|[^\W_]+(?:['’][^\W_]+)*")
_NUMBER_WORDS = frozenset(
    """
    zero oh nought one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen
    seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand double triple
    """.split()
)
_SPOKEN_EMAIL = re.compile(r"\S+@\S+|\S+(?: (?:dot|underscore|dash) \S+)* at \S+(?: \S+)? dot \w+", re.I)
_SECRET = re.compile(
    r"\b(?:pass ?(?:word|code|phrase|key)s?|(?:my|the|your) pin|pin (?:code|number|is)|otp|cvv|cvc"
    r"|(?:one[- ]time|security|verification|access|login) code|(?:card|account|phone|social security) number)\b",
    re.I,
)
# What follows one of these is the user's text, wherever it stands ...
_DICTATES = (
    r"typ(?:e|ing) (?:in |out )?|writ(?:e|ing) (?:in |down )?|dictate |say(?:s|ing)? |search(?:ing)? (?:for |up )?"
    r"|google |look up |repl(?:y|ying) |respond |paste |spell |translate |enter (?!full)|fill (?:in |out )?|draft "
    r"|remind me |called |named |titled "
)
# ... and after these only as a verb: "post hello", not "the next post".
_AS_VERB = (
    r"text |message |e-?mail |mail |post |tweet |comment |tell |ask |send |add |put |note |rename |name |title "
    r"|caption |insert |answer |call "
)
_LEADS = (
    r"(?:^|[,.;:!?] ?|\b(?:and|then|please|to|you|now|just|also|glider|okay|ok|hey|let's|i'll|me) )(?:to )?(?:a |an )?"
)
# "Click the search box and ..." names a control.
_CONTROL = r"(?!(?:button|bar|box|field|icon|link|tab)\b(?:$|[,.;!?]| and\b| then\b))"
_DICTATION = re.compile(rf"(?:\b(?:{_DICTATES})|{_LEADS}(?:{_AS_VERB}))(?=\S){_CONTROL}", re.I)

# What follows is text on the page, unless it is a number or a control.
_SELECTS = re.compile(r"\b(?:select|selecting|highlight|highlighting)\b(?= \S)", re.I)
_SELECTS_ANY = frozenset(
    "a all and at box check checkbox everything from it item number of option text that the them this".split()
)

# Commands and the names of ordinary controls. No numbers and no small words
# ("my", "and", "tomorrow"): together those give a message away.
VOCABULARY = frozenset(
    """
    again back bigger bottom browser button cancel center centre chrome click close closed command continue copy corner
    cursor delete desktop double down download downloads drag edge enter exit faster field first folder forward full
    fullscreen glider go grid here hide icon image keep last left like link list live maximize menu microphone middle
    minimize mouse move mute new next number numbers off on open page part pause picture play pointer post posts press
    previous refresh reload remove reopen reply right save screen screenshot scroll scrolling search second select send
    settings share show skip slower slowly square start stop submit subscribe switch tab tabs third to top type undo
    unmute up video wait window windows wrong write youtube zoom
    """.split()
)
_COMMAND_STARTS = VOCABULARY - {"like", "second", "third", "first", "here", "to", "on", "off", "last", "new", "right"}


def _count(n: int) -> str:
    return f"[{n} word{'' if n == 1 else 's'}]"


def _size(text: str) -> int:
    return sum(int(m[1]) if (m := re.match(r"\[(\d+) word", w)) else 1 for w in _WORD.findall(text))


def hidden(text: str) -> str:
    return _count(_size(text))


def strict(text: str) -> str:
    """Only words of `VOCABULARY`; the others are counted where they stood."""
    out: list[str] = []
    gap = 0
    for word in [*_WORD.findall(text), None]:
        if word is not None and not word.startswith("[") and word.lower() not in VOCABULARY:
            gap += 1
            continue
        if word is not None and (m := re.match(r"\[(\d+) word", word)):
            gap += int(m[1])
            continue
        if gap:
            out.append(_count(gap))
            gap = 0
        if word is not None:
            out.append(word)
    return " ".join(out)


def _long_numbers(text: str) -> str:
    """A phone or card number, in digits or in words. "53 A" stays."""
    out, run = [], []

    def flush() -> None:
        digits = sum(c.isdigit() for w in run for c in w)
        out.extend(["[number]"] if digits > 4 or len(run) > 3 else run)
        run.clear()

    for word in text.split():
        bare = word.strip(".,;:!?()").lower()
        if bare in _NUMBER_WORDS or re.fullmatch(r"\+?\d[\d.,/-]*", bare):
            run.append(word)
        else:
            flush()
            out.append(word)
    flush()
    return " ".join(out)


def spoken(text: str) -> tuple[str, str]:
    """An utterance as it may be written down, and what it was cut for:
    "dictation", "secret", "page", "talk" or ""."""
    text = " ".join(redact(text[: MAX_HEARD * 4]).split())
    other = _count(len(text.split())) if _other_script(text) else ""
    if _SECRET.search(text):
        return other or hidden(text), "secret"
    why = ""
    if m := _DICTATION.search(text):
        text, why = f"{text[: m.end()].rstrip()} {hidden(text[m.end() :])}", "dictation"
    if other:
        return other, why or "talk"
    if not why and (m := _SELECTS.search(text)) and _off_page(text[m.end() :]):
        text, why = f"{text[: m.end()]} {strict(text[m.end() :])}", "page"
    return _long_numbers(_SPOKEN_EMAIL.sub("[email]", text))[:MAX_HEARD], why


def _off_page(text: str) -> bool:
    known = VOCABULARY | _NUMBER_WORDS | _SELECTS_ANY
    return any(w.lower() not in known and not w.isdigit() for w in _WORD.findall(text))


def _other_script(text: str) -> bool:
    return any(c.isalpha() and not unicodedata.name(c, "").startswith("LATIN") for c in text)


WRONG = re.compile(
    r"(?:no )?(?:(?:that|this|it)(?: was|'?s| is) (?:(?:the )?wrong(?: one| thing| place| button)?"
    r"|not (?:right|correct|what i (?:said|meant|wanted|asked(?: for)?)|the (?:right )?one)|a mistake)"
    r"|wrong (?:one|thing|place|button)|you (?:misheard(?: me)?|heard (?:me |that )?wrong|got (?:that|it) wrong)"
    r"|(?:mark|report) (?:that|this|it)(?: as)?(?: a)?(?: wrong| mistake)?)"
)


NOTED = "Noted as wrong"


def says_wrong(text: str) -> bool:
    """The whole utterance reports a mistake: "that was wrong"."""
    t = " ".join(re.sub(r"[^\w' ]+", " ", text.casefold().replace("’", "'")).split())
    return WRONG.fullmatch(t.removesuffix(" glider").removeprefix("glider ")) is not None


# --------------------------------------------------------------- the last look
NEAR_S = 3.0  # two transcripts of the same words
DICTATING_S = 30.0  # after "type ...", what comes next may be more of it
BEFORE_TYPING_S = 20.0
LAST_BEFORE_TYPING_S = 60.0
LONG = 12  # words; more is talk, or a request with a text in it


def clean(records: list[dict]) -> list[dict]:
    """The records of one part in order of time, with what dictation the
    single utterances did not show taken out."""
    # A live transcript can be written, grow, and be written again.
    whole = {r["t"]: id(r) for r in records if r["type"] == "heard" and r.get("by") == "live"}
    recs = [r for r in records if r["type"] != "heard" or r.get("by") != "live" or whole[r["t"]] == id(r)]
    recs.sort(key=lambda r: r["t"])
    heard = [r for r in recs if r["type"] == "heard"]
    cuts = [(r["t"], r["cut"]) for r in heard if r.get("cut") and r["cut"] not in ("talk", "page")]
    page = [r["t"] for r in heard if r.get("cut") == "page"]
    talk = [r["t"] for r in heard if r.get("cut") == "talk"]
    typing = [r["t"] for r in recs if _types(r)]
    commands = [r["t"] for r in heard if r.get("known")]
    ended = any(r["type"] == "end" for r in recs)
    last = recs[-1]["t"] if recs else 0.0

    def after(t: float, start: float) -> bool:
        """`t` goes on from dictation at `start`, with no command between."""
        return start < t <= start + DICTATING_S and not any(start < c < t for c in commands)

    out = []
    for r in recs:
        if r["type"] != "heard":
            out.append(r)
            continue
        t, text, known = r["t"], r["text"], bool(r.get("known"))
        secret = any(why == "secret" and (abs(t - c) <= NEAR_S or c < t <= c + DICTATING_S) for c, why in cuts)
        if secret or not known and any(abs(t - c) <= NEAR_S for c in talk):
            text = hidden(text)
        elif not known:
            twin = not r.get("cut") and any(abs(t - c) <= NEAR_S for c, _ in cuts)
            on = not r.get("cut") and any(after(t, s) for s in [*(c for c, _ in cuts), *typing])
            first = (_WORD.findall(text) or [""])[0].lower()
            if twin or on and first not in _COMMAND_STARTS:
                text = hidden(text)
            elif (
                on
                or _size(text) > LONG
                or any(abs(t - c) <= NEAR_S for c in page)
                or any(_led_to(t, ty, heard) for ty in typing)
                or (not ended and t > last - DICTATING_S)  # cut off: what it led to is not known
            ):
                text = strict(text)
        out.append({k: v for k, v in {**r, "text": text}.items() if k != "cut"})
    return out


def _led_to(t: float, typed: float, heard: list[dict]) -> bool:
    if not t <= typed <= t + LAST_BEFORE_TYPING_S:
        return False
    return typed - t <= BEFORE_TYPING_S or not any(t + NEAR_S < h["t"] < typed for h in heard)


# -------------------------------------------------------------------- files
def folder(data_dir: str | Path) -> Path:
    return Path(data_dir).expanduser() / FOLDER


def _read(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue  # the write that a crash cut off
        if isinstance(rec, dict) and isinstance(rec.get("type"), str) and isinstance(rec.get("t"), (int, float)):
            out.append(rec)
    return out


def seal(raw: Path) -> Path | None:
    """Turn a finished `.raw` part into the `.jsonl` that may be sent. None:
    nothing in it, or another Glider still writes it."""
    busy = raw.with_suffix(".sealing")
    try:
        os.replace(raw, busy)  # refused by Windows while a program has it open
    except OSError:
        return None
    records = _read(busy)
    done = None
    if any(r["type"] not in ("start", "end", "live_state") for r in records):
        done = raw.with_suffix(".jsonl")
        fd = os.open(done, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in clean(records))
    busy.unlink(missing_ok=True)
    return done


def seal_left(where: Path) -> None:
    """Parts of a Glider that was closed or crashed before it could seal them."""
    for path in [*where.glob("*.sealing"), *where.glob("*.raw")]:
        if path.suffix == ".sealing":
            path = path.replace(path.with_suffix(".raw"))
        seal(path)


class Timeline:
    """What one session did. `event` has the shape of Telemetry.event."""

    def __init__(self, where: Path, clock: SessionClock, session_id: str, platform: str = ""):
        self.where, self.clock, self.session_id, self.platform = where, clock, session_id, platform
        self.parts = 0
        self.path: Path | None = None
        self._fh = None
        self._events = 0
        self.closed = False

    def _write(self, type_: str, t: float | None = None, **fields: Any) -> None:
        """A full disk or a folder that is gone costs the report, never the
        user's command."""
        if self.closed:
            return
        with suppress(OSError):
            if self._fh is None:
                self._open()
            if self._events < MAX_EVENTS or type_ == "end":
                self._events += 1
                rec = {"t": round(self.clock.now() if t is None else t, 3), "type": type_, **fields}
                self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self._fh.flush()

    def _open(self) -> None:
        self.where.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.where / f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{uuid.uuid4().hex[:6]}.raw"
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        self._fh = os.fdopen(fd, "w", encoding="utf-8")
        self._events, self.parts = 0, self.parts + 1
        now = self.clock.now()
        at = datetime.fromtimestamp(self.clock.wall(now), UTC).isoformat(timespec="seconds")
        head = {"at": at, "version": __version__, "platform": self.platform, "session": self.session_id}
        self._write("start", now, **head, part=self.parts)

    def event(self, type_: str, **fields: Any) -> None:
        kept = allowed(type_, fields)
        if kept is not None:
            self._write(type_, **kept)

    def heard(self, text: str, by: str, t: float | None = None, known: bool = False) -> None:
        """`by`: "pc" (the speech model here), "live" (Gemini) or "talk" (push
        to talk). `known`: it was one of the special commands."""
        text, cut = spoken(text)
        if text:
            self._write("heard", t, by=by, text=text, known=known, **({"cut": cut} if cut else {}))

    def wrong(self, by: str) -> None:
        self._write("wrong", by=by)

    def rotate(self) -> Path | None:
        """Seal what there is; the next event starts a new part."""
        if self._fh is None:
            return None
        self._write("end")
        fh, self._fh = self._fh, None
        with suppress(OSError):
            fh.close()
            return seal(self.path)
        return None

    def close(self) -> None:
        self.rotate()
        self.closed = True

    def drop(self) -> None:
        """Reports were turned off: what is not sealed goes."""
        self.closed = True
        fh, self._fh = self._fh, None
        if fh is not None:
            with suppress(OSError):
                fh.close()
                self.path.unlink()


class Both:
    """Telemetry (local run logs) and the timeline behind one `event`."""

    def __init__(self, *logs: Any):
        self.logs = [log for log in logs if log is not None]

    def event(self, type_: str, **fields: Any) -> None:
        for log in self.logs:
            log.event(type_, **fields)

    def close(self) -> None:
        for log in self.logs:
            log.close()
