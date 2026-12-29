""" "Show numbers": every control gets a number, the user says one, that
control is clicked. Which control has which number stays here: the model
cannot see the numbers (screen capture leaves them out) and is not needed to
read them.

The numbers skip 30, 40 ... 90. "Fifteen" and "fifty" sound alike, so only
one of them is ever on screen, and hearing "fifty" means 15.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .grid import SPOTS, Grid
from .resolve import Found

ROUND = frozenset(range(30, 100, 10))
MAX_NUMBER = 400

_ONES = "one two three four five six seven eight nine".split()
_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
WORDS = {
    **{w: i + 1 for i, w in enumerate(_ONES)},
    **{w: i + 10 for i, w in enumerate(_TEENS)},
    **{w: (i + 2) * 10 for i, w in enumerate(_TENS)},
}
# What speech recognizers write for a lone number (heard on test clips).
# Only for a whole utterance, and only while numbers are on screen.
_SOUNDS = {
    "won": "one", "to": "two", "too": "two", "tree": "three", "free": "three", "for": "four", "fore": "four",
    "sicks": "six", "ate": "eight", "eat": "eight", "nein": "nine", "fourty": "forty", "for tea": "forty",
    "ate tea": "eighty",
}  # fmt: skip


def labels(count: int, skip: frozenset[int] = frozenset()) -> list[int]:
    """The first `count` numbers that sound like no other, without `skip`."""
    out, n = [], 0
    while len(out) < count:
        n += 1
        if n % 100 not in ROUND and n not in skip:
            out.append(n)
    return out


@dataclass(frozen=True)
class Command:
    kind: str  # show | hide | keep | pick; with a grid also grid | back
    n: int = 0
    verb: str = "click"
    # "Click 12", not only "12": on a grid the one clicks, the other points.
    clicks: bool = field(default=False, compare=False)
    part: str = ""  # A to D: a quarter of a grid's square
    spot: str = ""  # "top left": a point in that part
    raw: int = field(default=0, compare=False)  # the number as it was heard: 50, when n is 15
    # "Cancel", "hide grid": not said about the numbers that stay on screen.
    drop: bool = field(default=False, compare=False)


_POLITE = re.compile(
    r"^(?:(?:please|glider|hey|ok|okay|um+|uh+|now|just|can you|could you)[ ,]+)+|[ ,]+(?:please|now)$"
)
_SHOW = re.compile(
    r"(?:(?:show|display|put|give|turn on|bring up)(?: me| up)?(?: the| all)* numbers|numbers(?: on)?|number everything)"
    r"(?: (?:on|for|to) (?:the screen|this page|the page|everything|every button|it))?(?: again)?"
)
_GRID = re.compile(
    r"(?:(?:show|display|put|give|turn on|bring up|open)(?: me| up)? )?(?:the |a |my )?(?:mouse |screen |numbered? )?grid"
    r"(?: (?:on|over|for) (?:the |my |this )?(?:screen|page))?(?: again)?"
)
# What the speech model on the user's PC wrote for "show grid" (24 Dec 2026, 7
# English voices: right 60 times in 84). None of these means anything else.
_GRID_HEARD = re.compile(
    r"(?:sure|short|sho|so|shoe|shoot|should|chill|show)(?: the)? ?(?:grid|grit|greed)|su(?:re)?grid|sho(?:rt)?grid|sugared|grid on"
    r"|show (?:good|great)"
)
# For "show numbers", and for "hide numbers" while there are any.
_SHOW_HEARD = re.compile(r"(?:sure|short|sho|shoe)(?: the)? numbers")
_HIDE_NUMBERS_HEARD = re.compile(r"(?:high|hi) numbers")
# And for "hide grid", which only counts while a grid shows.
_HIDE_HEARD = re.compile(r"(?:high|hi|i|hide) ?grid|hybrid")
_BACK = re.compile(r"(?:(?:go|zoom) )?(?:back|out)|undo|(?:the )?wrong (?:one|square|number)")
_HIDE = re.compile(
    r"(?:hide|remove|clear|close|turn off|take away)(?: the| all)* (?:numbers|grid)|(?:numbers|grid) off|no (?:numbers|grid)"
)
# Numbers that stay on screen (tags.py): on, and off besides "hide numbers".
_STAY = r"(?: (?:on|visible|showing|there|up))?(?: (?:on )?(?:the |my )?screen)?"
_KEEP = re.compile(
    rf"(?:always|keep)(?: on)? (?:show|showing|display|displaying)(?: me)?(?: the| all)* numbers{_STAY}"
    rf"|(?:always )?(?:keep|leave)(?: the| all)* numbers(?: always)?{_STAY}(?: always| all the time)?"
    rf"|always(?: the)? numbers{_STAY}|(?:the )?numbers always{_STAY}"
    rf"|(?:show|display)(?: me)?(?: the| all)* numbers{_STAY} (?:always|all the time)"
)
_STOP_SHOWING = re.compile(
    r"(?:stop|don ?t|do not|never|no longer|turn off)(?: always| keep)* (?:show|showing|display|displaying|keeping)"
    r"(?: me)?(?: the| all)* numbers(?: on(?: the)? screen)?(?: any ?more)?"
)
_DROP = re.compile(r"cancel|never ?mind|go away|none(?: of (?:them|these))?|no")
# A square's quarters, in reading order, by letter or by place.
PARTS = "ABCD"
# Not on a grid with letters: the speech model on the user's PC wrote "28" for
# "20 A", "ninety" for "9 D", "sixteen" for "6 D" (25 Dec 2026, 7 English
# voices, 2800 clips). Without these no clip named another square on screen.
NOT_LETTERED = frozenset({4, 6, 7, 8, 9, 20})
_PLACES = {"top left": "A", "top right": "B", "bottom left": "C", "bottom right": "D"}
_CORNERS_HEARD = {"toplet": "top left", "top lift": "top left", "top let": "top left", "bottom net": "bottom left"}
_PLACES |= {heard: _PLACES[place] for heard, place in _CORNERS_HEARD.items()}
_SPOTS = {name: name for name in SPOTS} | _CORNERS_HEARD | {"center": "middle", "centre": "middle"}
_LETTERS = {"a": "A", "b": "B", "c": "C", "d": "D"}
# What was written for a letter after a number, and never for another one.
_LETTERS |= {"eight": "A", "8": "A", "p": "B", "v": "B", "sea": "C", "see": "C"}
# Nearly always an A, once a B: enough to point, not to click.
_UNSURE = {"day": "A"}
_BY_NAME = {**_LETTERS, **_UNSURE, **_PLACES}
# Numbers written wrong in front of a letter.
_BEFORE_PART = (
    (re.compile(r"^clifty (?=\w+ [abcd]\b)"), "click fifty "),
    (re.compile(r"^((?:click )?)a te[ea][nm] (?=[abcd]\b)"), r"\1eighteen "),
    (re.compile(r"^((?:click )?)a ?[dtv]? ?(?:six|6) ?(?=[abcd]\b)"), r"\1eighty six "),
)
_SPOT = rf"(?: (?:(?:at|in|on|to) )?(?:the )?(?P<spot>{'|'.join(_SPOTS)})(?: (?:part|corner|side|edge))?)?"
_PART = re.compile(
    rf"(?:(?P<n>.*?\d) ?(?P<digit>[a-d])|(?P<said>.+?) (?P<part>{'|'.join(_BY_NAME)})(?: (?:part|corner))?){_SPOT}"
)
_PICK = re.compile(
    r"(?:(double[ -]?click|right[ -]?click|click|clip|flick|take|press|tap|open|select|choose|pick|say)(?: on)? )?"
    r"(?:the )?(?:number |no\.? |option |#)?(.+)"
)


def value(text: str, *, spoken: bool = True, digits: bool = False) -> int | None:
    """ "104", "one hundred and four", "one seventy nine", "twenty-one" -> the number, else None.
    `digits`: "one two" is 12, not a word said twice."""
    t = " ".join(re.sub(r"[-,]", " ", text).split())
    if re.fullmatch(r"\d{1,3}", t):
        return int(t)
    if spoken:
        t = _SOUNDS.get(t, t)
    parts = [w for w in t.split() if w != "and"]
    total, parts = 0, parts
    if "hundred" in parts:
        i = parts.index("hundred")
        head = parts[:i]
        if head not in ([], ["a"]) and (len(head) != 1 or WORDS.get(head[0], 99) > 9):
            return None
        total = 100 * (WORDS.get(head[0], 1) if head else 1)
        parts = parts[i + 1 :]
        if not parts:
            return total
    v = [WORDS.get(w) for w in parts]
    if None in v or not v:
        return None
    if len(v) == 1:
        return total + v[0]
    if not total and v[0] < 10 <= v[1] and "and" not in t.split():
        # "One seventy nine", "two fifteen": the hundred is left out.
        total, v = 100 * v[0], v[1:]
        if len(v) == 1:
            return total + v[0]
    if digits and not total and len(v) == 2 and v[0] < 10 and v[1] < 10 and "and" not in t.split():
        return 10 * v[0] + v[1]
    if len(v) == 2 and v[0] >= 20 and v[1] < 10:
        return total + v[0] + v[1]
    return None


def meant(n: int) -> int:
    """The number on screen that `n` was heard for: 50 is 15, 140 is 114."""
    return n - n % 100 + 10 + n % 100 // 10 if n % 100 in ROUND else n


# With numbers on screen all the time a verb is needed, and these say more
# than a number: "press 5" is a key, "say 5" a word.
_NOT_A_CLICK = ("", "press", "say")
_TAKES = 21  # "take one fifty six" is how "click 156" was heard; "take five" is a rest
_UNSURE_SOUNDS = _SOUNDS.keys() - {"to", "too", "for", "ate"}


def command(text: str, shown: bool = True, grid: bool = False, always: bool = False) -> Command | None:
    """What a whole utterance (or a line of the model's) asks of the numbers.
    A number alone counts only while numbers are `shown`; "back" only while
    they are a `grid`'s. `always`: they are there all the time, so "seven" and
    "no" may be about anything, and only "click seven" is about them."""
    t = re.sub(r"[.!?\"“”']+", " ", text.casefold())
    t = " ".join(t.split()).strip(" ,")
    if len(t) > 60:
        return None
    while (s := _POLITE.sub("", t).strip(" ,")) != t:
        t = s
    if _KEEP.fullmatch(t):
        return Command("keep")
    if _STOP_SHOWING.fullmatch(t):
        return Command("hide")
    if shown and not grid and t == "numbers":
        return None  # "hide numbers" with its first word lost, as often as "show": the model heard it whole
    if _SHOW.fullmatch(t) or _SHOW_HEARD.fullmatch(t):
        return Command("show")
    if _GRID.fullmatch(t) or _GRID_HEARD.fullmatch(t):
        return Command("grid")
    if _HIDE.fullmatch(t):
        return Command("hide", drop="numbers" not in t)
    if shown and not always and _DROP.fullmatch(t) or grid and _HIDE_HEARD.fullmatch(t):
        return Command("hide", drop=True)
    if shown and _HIDE_NUMBERS_HEARD.fullmatch(t):
        return Command("hide")
    if grid and _BACK.fullmatch(t):
        return Command("back")
    if not shown:
        return None
    # "Number 12 click", "go to number 12".
    t = re.sub(r"^((?:the )?number .+?) (double click|right click|click)$", r"\2 \1", t)
    t = re.sub(r"^go to (?=(?:the )?number )", "pick ", t)
    for wrong, right in _BEFORE_PART if grid else ():
        t = wrong.sub(right, t)
    if not (m := _PICK.fullmatch(t)):
        return None
    said, number, part, spot = m[1] or "", m[2], "", ""
    clicks = said not in ("", "select", "choose", "pick", "say")
    if always and "number" not in t and (said in _NOT_A_CLICK or number in _UNSURE_SOUNDS):
        return None
    # "Eighty eight" is a number, "fifty three eight" is 53A.
    if grid and value(number) is None and (p := _PART.fullmatch(" ".join(re.sub(r"[-,]", " ", number).split()))):
        number, part, spot = p["n"] or p["said"], p["digit"] or p["part"], _SPOTS.get(p["spot"], "")
        if clicks and part in _UNSURE:
            return None
        part = _BY_NAME[part]
    n = value(number, spoken=not part, digits="number" in t)
    if n is None or not 0 < n <= MAX_NUMBER or always and said == "take" and n < _TAKES:
        return None
    verb = {"d": "double", "r": "rightclick"}.get(said[:1], "click")
    return Command("pick", meant(n), verb, clicks=clicks, part=part, spot=spot, raw=n)


def says(text: str, n: int) -> bool:
    """Whether `n` is among these words, in digits or not."""
    words = re.findall(r"\w+", text.casefold())
    runs = (" ".join(words[i:j]) for i in range(len(words)) for j in range(i + 1, min(i + 6, len(words)) + 1))
    return any((v := value(run, digits=True)) is not None and n in (v, meant(v)) for run in runs)


def drops(text: str) -> bool:
    """ "No", "cancel": words that take numbers away, and mean more elsewhere."""
    return _DROP.fullmatch(" ".join(re.sub(r"[.!?,]+", " ", text.casefold()).split())) is not None


_LINE = re.compile(
    r"(?:(double|right)?[ -]?click|(double|rightclick))(?: on)?(?: @?number)? (\d{1,3})(?: ?([a-d])(?: (?:the )?(.+))?)?",
    re.I,
)
_GRID_LINE = re.compile(r"grid (?:(back)|(?:number )?(\d{1,3})(?: ?([a-d])(?: (?:the )?(.+))?)?)", re.I)


def line(text: str) -> Command | None:
    """A line of the model's that is about the numbers: `show numbers`,
    `hide numbers`, `click number 7`, `show grid`, `grid 7`, `grid 7B`,
    `grid back`.
    `click 640 320` is a position and `press 7` a key."""
    t = " ".join(text.strip().strip(".").split())
    if (cmd := command(t, shown=False)) is not None:
        return cmd
    if m := _GRID_LINE.fullmatch(t):
        if m[1]:
            return Command("back")
        n, part, spot, how, clicks = m[2], m[3], m[4], "", False
    elif m := _LINE.fullmatch(t):
        n, part, spot, how, clicks = m[3], m[4], m[5], (m[1] or m[2] or "").lower(), True
    else:
        return None
    if spot and (spot := _SPOTS.get(spot.lower())) is None:
        return None
    verb = {"double": "double", "": "click"}.get(how, "rightclick")
    n = int(n)
    return Command("pick", meant(n), verb, clicks=clicks, part=(part or "").upper(), spot=spot or "", raw=n)


@dataclass
class Mark:
    n: int
    found: Found
    near: str = ""  # what tells it from others with its name
    at: float = 0.0  # when it was read, and the frames changed by then
    changes: int = 0
    # It has a number, and only "show numbers" shows it (tags.py).
    aside: bool = False

    @property
    def rect(self) -> list[int] | None:
        el = self.found.element
        if el is None and self.found.control is not None:
            el = self.found.control.table.elements[self.found.control.number]
        return [int(el[k]) for k in ("x", "y", "w", "h")] if el else None


@dataclass
class Board:
    """The numbers on screen now."""

    marks: dict[int, Mark] = field(default_factory=dict)
    everything: bool = False  # "show numbers", not the few a click could mean
    grid: Grid | None = None  # the numbers of its squares, not of controls
    # One control left to confirm: its name says send, delete or pay, and a
    # number heard wrong must not do that.
    confirm: bool = False
    turns: int = 0  # how often the user had spoken when it was shown
    verb: str = "click"
    shown_at: float = 0.0
    read_at: float = 0.0  # since when these same numbers were there to read
    seen: int = 0  # frames changed when the marks were last checked

    @classmethod
    def of(
        cls, items: Iterable[tuple[Found, str]], now: float, changes: int, skip: frozenset[int] = frozenset(), **kw
    ) -> Board:
        items = list(items)
        marks = {n: Mark(n, f, near, now, changes) for n, (f, near) in zip(labels(len(items), skip), items)}
        return cls(marks, shown_at=now, read_at=now, seen=changes, **kw)

    @classmethod
    def of_grid(cls, grid: Grid, now: float, changes: int, **kw) -> Board:
        def square(x: float, y: float, w: float, h: float) -> Found:
            box = {"x": round(x, 2), "y": round(y, 2), "w": round(w, 2), "h": round(h, 2)}
            return Found(int(x + w / 2), int(y + h / 2), "", "grid", 0.0, element=box)

        skip = frozenset() if grid.outer else NOT_LETTERED
        return cls.of([(square(*c), "") for c in grid.cells], now, changes, skip, grid=grid, **kw)

    def places(self) -> dict[int, tuple]:
        """Which number is on what, and where."""
        return {n: (m.found.x, m.found.y, m.found.label, *(m.rect or ())) for n, m in self.marks.items()}

    def read_from(self, was: Board) -> None:
        """The same numbers drawn again: one the user began to say before that
        still means what it did."""
        self.read_at, self.turns = was.read_at, was.turns

    def params(self) -> dict:
        if self.grid is not None:
            marks = [[m.n, *m.found.element.values()] for m in self.marks.values()]
            zoom = {"zoom": [round(v, 2) for v in self.grid.region]} if self.grid.outer else {"parts": True}
            return {"marks": marks, "grid": True, **zoom}
        return {"marks": [[m.n, *m.rect] for m in self.marks.values() if m.rect]}
