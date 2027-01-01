"""Resolve a spoken target ("the search field", "the second result") to a point.

Order, cheapest first:
1. the accessibility tree from the client (zero model cost, a few ms);
2. a grounding model on the newest frame (configurable: Gemini computer use,
   any vision model through a provider spec, or a local MLX/LM Studio server
   through `openai-compatible:` / `lmstudio:`).

The live model never sends raw coordinates it is unsure of: it names the
target and this module finds it.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Awaitable, Callable

from .. import instant, web_targets
from ..capture.ring import FrameRing
from ..commands import POINTER, Command, parse_line
from ..decide.local import risky
from ..elements import ElementStore, ElementTable
from ..providers.base import Message
from ..types import Frame

TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
BUTTON_ROLES = {
    "AXButton",
    "AXMenuButton",
    "AXPopUpButton",
    "AXLink",
    "AXCheckBox",
    "AXRadioButton",
    "AXTab",
    "AXMenuItem",
}
ROLE_WORDS: dict[str, set[str]] = {
    "field": TEXT_ROLES,
    "box": TEXT_ROLES,
    "input": TEXT_ROLES,
    "textbox": TEXT_ROLES,
    "searchbox": TEXT_ROLES,
    "bar": TEXT_ROLES,
    "button": BUTTON_ROLES,
    "link": {"AXLink"},
    "checkbox": {"AXCheckBox"},
    "tab": {"AXTab", "AXRadioButton"},
    "menu": {"AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXMenuBarItem"},
}
ORDINALS = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
    "fifth": 5,
    "5th": 5,
    "sixth": 6,
    "6th": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
    "last": -1,
}
STOP = {
    "the",
    "a",
    "an",
    "on",
    "in",
    "of",
    "to",
    "at",
    "for",
    "please",
    "that",
    "this",
    "it",
    "one",
    "item",
    "element",
    "named",
    "called",
    "labeled",
    "with",
    "list",
    "page",
    "screen",
    "window",
    "click",
    "open",
    "press",
    "tap",
}
# Never part of what is asked for, even in a control's own name.
ARTICLES = {"the", "a", "an", "please"}
# Say what kind of thing the target is, not what it is called: they count
# when a control's name has them and are not missed when it has not.
KIND_WORDS = {"icon", "dropdown", "toggle", "switch", "option", "text", "input", "logo"}
INTERACTIVE = (
    TEXT_ROLES | BUTTON_ROLES | {"AXCell", "AXRow", "AXMenuBarItem", "AXDisclosureTriangle", "AXImage", "AXStaticText"}
)


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        # Plurals match their singular; a stop word ("this") is no plural.
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") and w not in STOP else w)
    return out


# What people call a control that its name calls otherwise: X names its
# heart "N Likes. Like" and its retweet "N reposts. Repost".
SYNONYMS = {"heart": "like", "retweet": "repost", "tweet": "post"}
# Words for the item a control belongs to ("like this post"): kept when a
# control's name has them too, dropped when nothing fits every word (a Like
# button's name never says "post").
ITEM_WORDS = {"post", "comment", "reply", "message", "video", "photo", "story", "reel", "article", "result"}
# Of those, what a page's own links are called: "the budget 2027 story".
CONTENT_WORDS = {"post", "video", "photo", "story", "reel", "article", "result"}
# Below this fit with every word, a target's item words are dropped.
ITEM_WORD_FIT = 0.75
# A repeated control (one per post in a feed) sits in this many items or more.
REPEATED = 2


def _has_digit(w: str) -> bool:
    return any(ch.isdigit() for ch in w)


def shape(c: dict) -> tuple[str, str]:
    """A control's role and the words of its name without numbers: every
    post's "N Likes. Like" has the same shape as a post's plain "Like"."""
    name = next((str(c[k]) for k in ("title", "label", "placeholder") if c.get(k)), "")
    return role_of(c), " ".join(sorted({w for w in words(name) if not _has_digit(w)}))


def item_view(group: list[dict], view: tuple[float, float]) -> dict:
    """The repeated control of the item the user is looking at: the one whose
    item shows most between `view` (top, bottom). A feed puts the control at
    the bottom of each item (X's Like under its post), so an item runs from
    the previous control down to its own; the topmost control's item starts
    above the screen and shows only its last part."""
    top, bottom = view
    ordered = sorted(group, key=lambda c: (c.get("y", 0), c.get("x", 0)))
    best, shown_best = ordered[0], -1.0
    prev_end = top
    for c in ordered:
        end = c.get("y", 0) + c.get("h", 0)
        shown = max(0.0, min(end, bottom) - max(prev_end, top))
        if shown > shown_best:
            best, shown_best = c, shown
        prev_end = end
    return best


@dataclass
class Found:
    x: int
    y: int
    label: str
    via: str  # "ax" | "grounder:<name>"
    ms: float
    score: float = 1.0
    role: str = ""
    # The AX element it was found as (None for bare pixels): the safety
    # check names the control a click lands on with it when the client sends
    # no element table (Drive across apps).
    element: dict | None = None
    control: web_targets.Target | None = None
    desktop_request: web_targets.Request | None = None
    target: str = ""  # what was asked for, to look it up again
    # Where every control with its name was, itself included.
    peers: frozenset = frozenset()

    def as_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "label": self.label, "via": self.via, "ms": round(self.ms, 1)}


# The Windows and Linux clients name roles plainly (protocol: "button",
# "field"); the matcher's role sets use the macOS names. Unmapped roles
# (already AX names, or "group") stay as they are.
CLIENT_ROLES = {
    "button": "AXButton",
    "field": "AXTextField",
    "link": "AXLink",
    "tab": "AXTab",
    "menuitem": "AXMenuItem",
    "cell": "AXCell",
    "row": "AXRow",
    "checkbox": "AXCheckBox",
    "radio": "AXRadioButton",
    "combobox": "AXComboBox",
    "slider": "AXSlider",
    "text": "AXStaticText",
    "image": "AXImage",
}


# Text boxes a click puts the caret in. A combo box is left out: its right
# end is usually the drop-down arrow.
FIELD_ROLES = {"AXTextField", "AXTextArea", "AXSearchField"}
PASSIVE_ROLES = {"AXStaticText", "AXImage", "AXGroup", "group", "article", "document", "AXWebArea"}


def _inside(o: dict, x: float, y: float) -> bool:
    return o.get("x", 0) <= x < o.get("x", 0) + o.get("w", 0) and o.get("y", 0) <= y < o.get("y", 0) + o.get("h", 0)


# A link this tall (frame pixels) has two lines or more, or is a padded one
# that a click anywhere in presses. On 19 such links of eight sites the box's
# middle hit 9, its lower left corner all 19 (22 Dec 2026).
WRAPPED_H = 26


def wrapped(c: dict) -> bool:
    """A link in a paragraph that goes on in the next line: its box holds text
    that is not its own, but its last line starts at the box's left."""
    w, h = c.get("w", 0), c.get("h", 0)
    return role_of(c) == "AXLink" and h >= WRAPPED_H and w > 1.5 * h and len(visible_name(c)) >= 8


def click_point(c: dict, others: list[dict] | None = None) -> tuple[int, int]:
    """Where to click `c`: its centre, unless a smaller control sits there
    (a link or chip inside a text box, a button on a tile): then the first
    free spot of its right end, left end, top or bottom. A text box that
    holds text is clicked at its right end, where the caret goes to the end
    of the text, so a link or chip inside it is never clicked by mistake."""
    x, y, w, h = c.get("x", 0), c.get("y", 0), c.get("w", 0), c.get("h", 0)
    cx, cy = x + w / 2, y + h / 2
    ix, iy = min(24.0, w / 4), min(12.0, h / 4)
    spots = [(cx, cy), (x + w - ix, cy), (x + ix, cy), (cx, y + iy), (cx, y + h - iy)]
    if role_of(c) in FIELD_ROLES and c.get("value"):
        spots.insert(0, (x + w - ix, cy))
    if wrapped(c):
        spots.insert(0, (x + min(10.0, w / 8), y + h - min(10.0, h / 4)))
    area = w * h
    inner = [
        o
        for o in others or []
        if o is not c
        and o.get("w", 0) > 0
        and o.get("h", 0) > 0
        and o.get("w", 0) * o.get("h", 0) < area
        # A label or icon inside the target is part of it: clicking it is fine.
        and role_of(o) not in PASSIVE_ROLES
    ]
    for px, py in spots:
        if not any(_inside(o, px, py) for o in inner):
            return int(px), int(py)
    return int(cx), int(cy)


# Words that ask for the browser or app itself, not the page in it.
CHROME_WORDS = {
    "tab",
    "address",
    "url",
    "omnibox",
    "back",
    "forward",
    "reload",
    "refresh",
    "extension",
    "bookmark",
    "toolbar",
    "browser",
    "shield",
    "sidebar",
    "download",
    "profile",
}
PAGE_ROLES = {"document", "AXWebArea"}


def outside_page(candidates: list[dict], target_words: list[str]) -> set[int]:
    """ids of the controls outside the page when the app shows one (a web
    page's document): a browser's toolbar and extension buttons, whose
    names can be anything (an extension named after the newest email).
    Empty when the target asks for the browser itself or there is no page."""
    if any(w in CHROME_WORDS for w in target_words):
        return set()
    pages = [c for c in candidates if role_of(c) in PAGE_ROLES and c.get("w", 0) * c.get("h", 0) > 0]
    if not pages:
        return set()
    out = set()
    for c in candidates:
        if role_of(c) in PAGE_ROLES:
            continue
        cx, cy = c.get("x", 0) + c.get("w", 0) / 2, c.get("y", 0) + c.get("h", 0) / 2
        if not any(_inside(p, cx, cy) for p in pages):
            out.add(id(c))
    return out


def looks_like_browser(candidates: list[dict]) -> bool:
    """A web browser in front: a page (document) and an address field
    ("Address and search bar", "Search with Google or enter address")."""
    toolbar = outside_page(candidates, [])
    return any(
        id(c) in toolbar
        and role_of(c) in FIELD_ROLES | {"AXComboBox"}
        and c.get("w", 0) > 0
        and c.get("h", 0) > 0
        and web_targets.address_bar(visible_name(c))
        for c in candidates
    )


def role_of(c: dict) -> str:
    role = c.get("role", "")
    return CLIENT_ROLES.get(role, role)


def box(c: dict) -> tuple:
    return tuple(c.get(k) for k in ("x", "y", "w", "h"))


def named_like(c: dict, candidates: list[dict]) -> frozenset:
    """Where every control with the same role and name is."""
    key = (role_of(c), visible_name(c))
    same = (x for x in candidates if (role_of(x), visible_name(x)) == key and x.get("w", 0) > 0 and x.get("h", 0) > 0)
    return frozenset(map(box, same))


def short_name(c: dict) -> str:
    return f'@"{visible_name(c)[:60]}"'


def candidate_text(c: dict) -> str:
    return " ".join(str(c.get(k) or "") for k in ("title", "label", "placeholder", "id", "value"))


def describe(c: dict) -> str:
    name = next((c[k] for k in ("title", "label", "placeholder", "id") if c.get(k)), "")
    return f"{c.get('role', '')} '{name}'".strip()


def visible_name(c: dict) -> str:
    return next((str(c[k]) for k in ("title", "label", "placeholder") if c.get(k)), "")


def name_words(c: dict) -> list[str]:
    return [SYNONYMS.get(w, w) for w in words(visible_name(c))]


def page_name(target: str) -> str:
    """What a control asked for as `target` would be called on the page:
    "the Subscribe button" is called Subscribe."""
    t = " ".join(target.split()).strip(" .\"'“”")
    t = re.sub(r"^(?:the|an?) (?=.)", "", t, flags=re.I)
    return re.sub(rf"(?<=.) (?:{'|'.join(sorted(ROLE_WORDS.keys() | KIND_WORDS))})$", "", t, flags=re.I).strip("\"'“”")


def same_name(c: dict, name: str) -> bool:
    """Word for word: case, punctuation and hyphens do not count."""
    plain = lambda t: re.findall(r"\w+", re.sub(r"['’]", "", t.casefold()))  # noqa: E731
    return plain(visible_name(c)) == plain(name) != []


def _searchable(c: dict) -> set[str]:
    """The words a control may be asked for by: what it shows. Its id counts
    only when it shows nothing (an unnamed icon button)."""
    text = " ".join(str(c.get(k) or "") for k in ("title", "label", "placeholder", "value"))
    return {SYNONYMS.get(w, w) for w in words(text if text.strip() else str(c.get("id") or ""))}


def _hit(w: str, names: set[str]) -> bool:
    """`w` is one of the names, or the start of one ("chat", "ChatGPT") when
    both are long enough to mean something: "x" is not "Xbox", nor 24 240."""
    if w in names:
        return True
    if len(w) < 4 or _has_digit(w):
        return False
    return any(len(x) >= 4 and not _has_digit(x) and (x.startswith(w) or w.startswith(x)) for x in names)


@dataclass
class Wanted:
    """A spoken target taken apart."""

    said: list[str]  # every word but the articles
    need: list[str]  # words the control must have
    roles: set[str] | None
    ordinal: int | None

    @property
    def phrases(self) -> list[list[str]]:
        """What the control may be called in full, the longest first: "menu
        button" is a control named that, or a button named "Menu"."""
        out = [self.said]
        if len(self.said) > 1 and self.said[-1] in ROLE_WORDS.keys() | KIND_WORDS:
            out.append(self.said[:-1])
        return out


def wanted(target: str, candidates: list[dict]) -> Wanted:
    target = re.sub(r"\b(check|text)[ -]box\b", r"\1box", target.lower())
    said = [SYNONYMS.get(t, t) for t in words(target) if t not in ARTICLES]
    kinds = [t for t in said if t in ROLE_WORDS]
    roles = ROLE_WORDS[kinds[-1]] if kinds else None
    ordinal = next((ORDINALS[t] for t in said if t in ORDINALS), None)
    if ordinal is not None and len(said) > 1:
        # "First name" is a name when a control is called that, not a count.
        for phrase in Wanted(said, [], roles, None).phrases:
            if len(phrase) > 1 and any(t in ORDINALS for t in phrase):
                n = len(phrase)
                for c in candidates:
                    nw = name_words(c)
                    if any(nw[i : i + n] == phrase for i in range(len(nw) - n + 1)):
                        return Wanted(said, phrase, roles, None)
    # Only the last role word is the role: "new tab button" is not "New message".
    last = len(said) - 1 - said[::-1].index(kinds[-1]) if kinds else -1
    need = [
        t
        for i, t in enumerate(said)
        if t not in STOP and t not in ORDINALS and t not in KIND_WORDS and (t not in ROLE_WORDS or i < last)
    ]
    if not need or all(t in ROLE_WORDS for t in need):
        # "Open button", "menu button": the word usually left out is the name.
        spare = [t for t in said if t not in ORDINALS]
        if spare and spare[-1] in ROLE_WORDS and len(spare) > 1:
            spare = spare[:-1]
        spare = [t for t in spare if any(_hit(t, _searchable(c)) for c in candidates)]
        need = [t for t in spare if t in ROLE_WORDS or t in STOP - {"it", "one", "item", "element"}]
    return Wanted(said, need, roles, ordinal)


def name_fit(said: list[str], c: dict) -> float:
    """How much of the control's own name the description covers: "New tab"
    fits "new tab button" fully, "New Tab Redirect" two thirds."""
    # Counts are not words of the name: "1234 Likes. Like" fits "like" as
    # well as a plain "Like" does, so a count never picks the post.
    nw = [w for w in name_words(c) if not _has_digit(w) or w in said]
    nw = [w for w in nw if w not in ARTICLES]
    return sum(1 for w in nw if w in said) / len(nw) if nw else 0.0


def named_exactly(want: Wanted, c: dict) -> bool:
    nw = [w for w in name_words(c) if w not in ARTICLES]
    joined = "".join(nw)  # "log in" and "login", "wi-fi" and "wifi"
    return bool(nw) and any(p == nw or "".join(p) == joined for p in want.phrases)


def score_candidate(want: Wanted, c: dict) -> float:
    """0 when the control lacks a word that was asked for: "submit order" is
    never "Cancel order". Otherwise by how much more than that its name says."""
    if c.get("w", 1) <= 0 or c.get("h", 1) <= 0 or role_of(c) in PAGE_ROLES:
        return 0.0
    if named_exactly(want, c):
        s = 1.0
    elif want.need:
        names = _searchable(c)
        if not all(_hit(w, names) for w in want.need):
            return 0.0
        s = 0.6 + 0.4 * name_fit(want.said, c)
    else:
        s = 0.9 if want.roles else 0.0
    role = role_of(c)
    if want.roles and role not in want.roles:
        if not want.need or (role in TEXT_ROLES) != (want.roles is TEXT_ROLES):
            return 0.0  # a "Search button" is not the Search field
        s *= 0.75  # "Settings button" for what the app calls a tab
    if role == "AXStaticText":
        s *= 0.8
    elif role == "AXImage":
        s *= 0.85
    elif role not in INTERACTIVE:
        s *= 0.6
    return s


def closeness(target: str, candidates: list[dict]) -> dict[int, float]:
    """For the choice question: how near each control is, however partly."""
    want = wanted(target, candidates)
    chrome = outside_page(candidates, want.said)
    out = {}
    for c in candidates:
        names = _searchable(c)
        s = sum(_hit(w, names) for w in want.need) / len(want.need) if want.need else 0.0
        s += 0.3 if want.roles and role_of(c) in want.roles else 0.0
        out[id(c)] = max(s, score_candidate(want, c)) * (0.5 if id(c) in chrome else 1.0)
    return out


# Two different controls whose fit differs by less than this are a close call.
CLOSE = 0.1


def _overlaps(a: dict, b: dict) -> bool:
    """One holds the other's centre: a link and the text in it, a row and its
    cell. Not two controls to choose between."""
    mid = lambda c: (c.get("x", 0) + c.get("w", 0) / 2, c.get("y", 0) + c.get("h", 0) / 2)  # noqa: E731
    return _inside(a, *mid(b)) or _inside(b, *mid(a))


def page_view(candidates: list[dict], view: tuple[float, float] | None) -> tuple[float, float] | None:
    pages = [p for p in candidates if role_of(p) in PAGE_ROLES and p.get("w", 0) * p.get("h", 0) > 0]
    if not pages:
        return view
    page = max(pages, key=lambda p: p.get("w", 0) * p.get("h", 0))
    return page.get("y", 0), page.get("y", 0) + page.get("h", 0)


def clear_item(group: list[dict], view: tuple[float, float] | None) -> dict | None:
    """`item_view`, only when no other item comes close. Where the topmost
    item starts is not known, so it counts for no more than the tallest of
    the others: three rows under a tall header are not "the first row"."""
    if view is None:
        return None
    top, bottom = view
    ordered = sorted(group, key=lambda c: (c.get("y", 0), c.get("x", 0)))
    ends = [c.get("y", 0) + c.get("h", 0) for c in ordered]
    if len(ordered) < 2:
        return ordered[0] if ordered else None
    tallest = max(b - a for a, b in zip(ends, ends[1:]))
    starts = [max(top, ends[0] - tallest), *ends[:-1]]
    shown = [max(0.0, min(e, bottom) - max(s, top)) for s, e in zip(starts, ends)]
    best, second = sorted(shown, reverse=True)[:2]
    return ordered[shown.index(best)] if best > 0 and best >= web_targets.CLEAR_ITEM * second else None


def where(c: dict, candidates: list[dict]) -> str:
    """What tells `c` from others with its name: the nearest other name in its
    own row, else just above it ("" when there is none)."""

    def named(o: dict) -> bool:
        return o is not c and bool(visible_name(o)) and visible_name(o) != visible_name(c) and o.get("w", 0) > 0

    x, y, w, h = (c.get(k, 0) for k in ("x", "y", "w", "h"))
    others = [
        o for o in candidates if named(o) and role_of(o) not in PAGE_ROLES and not _inside(o, x + w / 2, y + h / 2)
    ]
    # Buttons sit beside each other: a row's text or link says which row it is.
    text = [o for o in others if role_of(o) in ("AXStaticText", "AXLink", "AXCell", "AXRow", "row", "cell")]
    row = [o for o in text if min(y + h, o["y"] + o["h"]) - max(y, o["y"]) > 0.5 * min(h, o["h"])]
    if row:
        return visible_name(min(row, key=lambda o: abs(o["x"] - x)))[:60]
    above = [o for o in text if o["y"] + o["h"] <= y + h / 2 and o["x"] < x + w + 400 and o["x"] + o["w"] > x - 400]
    return visible_name(max(above, key=lambda o: o["y"] + o["h"]))[:60] if above else ""


@dataclass
class Match:
    el: dict
    score: float
    rivals: list[dict]  # other controls that fit as well
    twins: bool = False  # the rivals are the same control in other items
    more: list[dict] = field(default_factory=list)  # with twins: others that nearly fit

    def unasked_risk(self, target: str) -> bool:
        """Its name says something risky that was not asked for: "account"
        is not a request to click "Delete account"."""
        said = {SYNONYMS.get(t, t) for t in words(target)}
        return risky(" ".join(w for w in name_words(self.el) if w not in said))


# A point read off the screenshot is a few pixels out at best.
SNAP_PX = 12
# A control this much of the screen (a page, a list) says nothing about a point in it.
SNAP_MAX_AREA = 0.1


def snap(pt: tuple[int, int], candidates: list[dict], frame: tuple[int, int]) -> dict | None:
    """The control a point read off the screenshot is on, or just beside: the
    smallest one around it, else the only one within `SNAP_PX`."""
    x, y = pt
    small = [
        c
        for c in candidates
        if role_of(c) not in PASSIVE_ROLES
        and 0 < c.get("w", 0) * c.get("h", 0) <= SNAP_MAX_AREA * frame[0] * frame[1]
        and c.get("h", 0) > 0
    ]
    on = [c for c in small if _inside(c, x, y)]
    if on:
        return min(on, key=lambda c: c["w"] * c["h"])

    def gap(c: dict) -> float:
        dx = max(c["x"] - x, 0, x - (c["x"] + c["w"]))
        dy = max(c["y"] - y, 0, y - (c["y"] + c["h"]))
        return (dx * dx + dy * dy) ** 0.5

    near = [c for c in small if gap(c) <= SNAP_PX]
    return near[0] if len(near) == 1 else None


def match_ax(
    target: str,
    candidates: list[dict],
    threshold: float = 0.5,
    view: tuple[float, float] | None = None,
) -> tuple[dict, float] | None:
    """Best AX candidate for a description, with ordinals ("second result").
    `view`: the visible (top, bottom) of the screen in the candidates'
    pixels, for picking among a control repeated in every item of a feed
    when the app shows no page to measure."""
    m = best_match(target, candidates, threshold, view)
    return (m.el, m.score) if m else None


def best_match(
    target: str,
    candidates: list[dict],
    threshold: float = 0.5,
    view: tuple[float, float] | None = None,
) -> Match | None:
    """`match_ax` with the controls that fit as well as the best one."""
    request = web_targets.request(target, live=True)
    if request and request.label == "like" and not web_targets.PLAIN_ITEM.fullmatch(request.scope):
        return None  # "Like for @bob" needs the item's context, not name similarity
    want = wanted(target, candidates)
    chrome = outside_page(candidates, want.said)

    def score_all(w: Wanted) -> list[tuple[float, dict]]:
        scored = [(score_candidate(w, c), c) for c in candidates]
        scored = [(s, c) for s, c in scored if s >= threshold]
        # What the user names is almost always on the page: the browser's own
        # controls count only when nothing on the page fits.
        scored = [sc for sc in scored if id(sc[1]) not in chrome] or scored
        # "Toggle Contents": a word like "toggle" at the front is part of the
        # name when a control has it there.
        front = [t for t in w.said[:-1] if t in KIND_WORDS]
        return [sc for sc in scored if front and set(front) <= set(name_words(sc[1]))] or scored

    scored = score_all(want)
    if not scored:
        # "Like this post": nothing is named "like" and "post" both (a Like
        # button's name never says "post"), so the item word goes. What is
        # left must then be the whole name: "send message" may be "Send",
        # never "Send feedback".
        core = [t for t in want.need if t not in ITEM_WORDS]
        if core and core != want.need:
            # A headline says more than the user does: a link with two or more
            # of the words is "the ... story".
            headline = len(core) > 1 and any(t in CONTENT_WORDS for t in want.need)
            want = Wanted([t for t in want.said if t not in ITEM_WORDS], core, want.roles, want.ordinal)
            scored = [
                (s, c)
                for s, c in score_all(want)
                if name_fit(want.said, c) == 1.0 or headline and role_of(c) == "AXLink"
            ]
    if not scored:
        return None
    best = max(s for s, _ in scored)
    if want.ordinal is None:
        # Equal matches: what sits in an open menu, popover, sheet or dialog
        # (it is on top; the one behind may be covered), then the smallest (a
        # box around many items carries all their names, as Google Drive's
        # file grid does, and its centre is some other item), then the higher.
        s, c = max(
            scored,
            key=lambda sc: (
                round(sc[0], 3),
                bool(sc[1].get("layer")),
                -max(sc[1].get("w", 0), 0) * max(sc[1].get("h", 0), 0),
                -sc[1].get("y", 0),
            ),
        )
        layer = bool(c.get("layer"))
        same = [x for sx, x in scored if abs(sx - s) < 0.001 and shape(x) == shape(c) and bool(x.get("layer")) == layer]
        if len(same) >= REPEATED:
            # The same control in several items (every post's Like): the one of
            # the item on screen, not the topmost, whose post has mostly
            # scrolled away above it.
            seen = page_view(candidates, view)
            # Links with the same words ("4 hours ago", "Read more") lead to
            # different places and need not come one per item: ask.
            clear = clear_item(same, seen) if role_of(c) != "AXLink" else None
            if clear is not None:
                return Match(clear, s, [])
            if seen is not None:
                c = item_view(same, seen)
            others = [x for x in same if x is not c and not _overlaps(x, c)]
            if others:
                near = [x for sx, x in scored if s - sx < CLOSE and not any(x is o for o in same)]
                return Match(c, s, others, twins=True, more=[] if named_exactly(want, c) else near)
        exact, whole = named_exactly(want, c), name_fit(want.said, c) == 1.0
        rivals = [
            x
            for sx, x in scored
            if x is not c
            and s - sx < CLOSE
            and not (layer and not x.get("layer"))
            and not (exact and not named_exactly(want, x))
            and not (whole and name_fit(want.said, x) < 1.0)
            and not _overlaps(x, c)
        ]
        return Match(c, s, rivals)
    # Ordinals: among good matches, keep the most common role (rows of
    # results rather than the heading that also says "results"), then count
    # in reading order.
    group = [(s, c) for s, c in scored if s >= best - 0.15]
    counts: dict[str, int] = {}
    for _, c in group:
        counts[role_of(c)] = counts.get(role_of(c), 0) + 1
    role = max(counts, key=lambda r: (counts[r], r in INTERACTIVE and r != "AXStaticText"))
    group = sorted((c for _, c in group if role_of(c) == role), key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
    i = len(group) - 1 if want.ordinal == -1 else want.ordinal - 1
    return Match(group[i], best, []) if i < len(group) else None


def like_match(
    request: web_targets.Request, candidates: list[dict], view: tuple[float, float] | None
) -> dict | str | None:
    """The Like button asked for, why it cannot be told, or None (no Like on
    screen). Liked posts count too: a post already liked is said to be, never
    skipped for another one's Like."""
    outside = outside_page(candidates, [])
    likes = [
        c
        for c in candidates
        if web_targets.reaction(c) and id(c) not in outside and c.get("w", 0) > 0 and c.get("h", 0) > 0
    ]
    if not likes:
        return None
    if not web_targets.PLAIN_ITEM.fullmatch(request.scope):
        return web_targets.AMBIGUOUS
    n = wanted(request.scope, []).ordinal
    n = {"top": 1, "bottom": -1}.get(request.scope.split(" ")[0], n)
    if n is not None:
        ordered = sorted(likes, key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
        if n > len(ordered):
            return web_targets.AMBIGUOUS
        c = ordered[n - 1 if n > 0 else -1]
    else:
        c = likes[0] if len(likes) == 1 else clear_item(likes, page_view(candidates, view))
    if c is None or c.get("enabled") is False:
        return web_targets.AMBIGUOUS
    return web_targets.ALREADY if web_targets.reaction(c) == "liked" else c


class ProviderGrounder:
    """Ask a vision model for one `click X Y` line on the newest frame.

    Works with `gemini-computer-use:<model>` (native computer-use actions on
    a 0-999 grid, mapped back to frame pixels by the adapter), any provider
    that takes images, and local servers (MLX via `mlx_vlm.server` or LM
    Studio) through `openai-compatible:` / `lmstudio:` specs.
    """

    def __init__(self, spec: str, config):
        from ..providers import get_provider

        self.spec = spec
        self.provider = get_provider(spec, config)
        self.name = spec
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    async def locate(self, target: str, frame: Frame) -> tuple[int, int] | None:
        from ..commands import GRID, NORM1000, coordinate_space, grid_to_frame

        grid = coordinate_space(self.provider) == NORM1000  # e.g. Gemini models point on a 0-1000 grid
        units = (
            f"on a 0-{GRID} grid (0 0 top-left, {GRID} {GRID} bottom-right)"
            if grid
            else f"in screenshot pixels (the screenshot is {frame.width}x{frame.height})"
        )
        prompt = (
            f"Click the center of: {target}.\n"
            f'Reply with exactly one line `click X Y` {units}, or `say "not found"` if it is not visible.'
        )
        msgs = [
            Message("system", "You are a GUI grounding model. Output one command line only."),
            Message("user", prompt),
        ]
        text = ""
        self.calls += 1
        async for chunk in self.provider.stream(msgs, images=[frame], max_tokens=200):
            text += chunk
        t = getattr(self.provider, "timing", None)
        self.input_tokens += getattr(t, "input_tokens", 0) or 0
        self.output_tokens += getattr(t, "output_tokens", 0) or 0
        for line in text.splitlines():
            if grid:
                p = parse_line(line, width=GRID + 1, height=GRID + 1)
                p = grid_to_frame(p, frame.width, frame.height) if isinstance(p, Command) else p
            else:
                p = parse_line(line, width=frame.width, height=frame.height)
            if isinstance(p, Command) and p.verb in POINTER and "x" in p.args:
                return int(p.args["x"]), int(p.args["y"])
        return None


AxQuery = Callable[[], Awaitable[list[dict] | None]]
AxSearch = Callable[[list[str]], Awaitable[list[dict] | None]]
# Scrolls the page to the only control out of view with a name: how many have it.
Reveal = Callable[[str], Awaitable[int | None]]
AX_POLL_S = 0.25
# A page that scrolls to a control: looked at this often until it stands still.
REACH_S = 1.5
REACH_LOOK_S = 0.08
REACH_FRAME_S = 0.5
# The fallbacks after the AX tree, run side by side. The grounder took 4.5 to
# 8 s when it found the target; past 7 s the lookup reports a miss so the
# model can name the target otherwise instead of waiting.
CHOOSE_TIMEOUT_S = 3.0
GROUND_TIMEOUT_S = 7.0
GROUND_WITH_OPTIONS_S = 1.5
# Calls one lookup may make before its wait is over: the second is for a page
# that finished loading after the first.
EARLY_CALLS = 2
LIMITED = "The screenshot lookup is over the API key's limit. Name the target as it is written on screen"
# A match below this has the words but is the wrong kind of thing (a paragraph
# that mentions them): the screenshot decides, and it is only offered.
WEAK = 0.6
# Controls listed for the model to pick from when none is certain.
MAX_OPTIONS = 6
# A control close enough to be worth listing after a miss has half the words.
NEAR_ENOUGH = 0.5
# A close call is clicked only when the choice question is this sure.
SURE = 0.6


class _Early:
    """A grounder call made while `find` still waits for the control."""

    task: asyncio.Task | None = None
    frame: Frame | None = None
    changes = -1  # ring.changes when it looked
    calls = 0
    seen = -1  # ring.changes at the last look that found nothing

    def cancel(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()


class Resolver:
    """Tiers: AX fuzzy match (free, ms) -> a choice question over the numbered
    AX table (Decisions API, text only) -> pixel grounder on the frame."""

    def __init__(
        self,
        ax_query: AxQuery | None,
        grounder: ProviderGrounder | None,
        frame: Callable[[], Frame | None],
        chooser=None,
        max_choices: int = 40,
        *,
        elements: ElementStore | None = None,
        ring: FrameRing | None = None,
        ax_search: AxSearch | None = None,
        control_query=None,
    ):
        self.control_query = control_query
        self.ax_query = ax_query
        self.ax_search = ax_search
        self.elements = elements
        self.ring = ring  # a changed frame wakes a pending AX retry
        self.grounder = grounder
        self.frame = frame
        self.chooser = chooser  # a Decider; None disables the choice tier
        self.max_choices = max_choices
        self._why: dict[str, str] = {}
        self.stats = {"ax": 0, "ax_choice": 0, "grounder": 0, "miss": 0}
        self.limited = False  # the last lookup's grounder was refused for quota (HTTP 429)
        # After a miss: why, in one fixed word for the run log, and the real
        # controls it could be, each with what is around it.
        self.kind = ""
        self.options: list[tuple[Found, str]] = []
        self.likes: list[tuple[Found, str]] = []  # the Like buttons a "like" could mean

    def _listed(self, els: list[dict], cands: list[dict]) -> list[tuple[Found, str]]:
        return [(replace(self._found(c, "ax", 0.0, 0.8, cands), ms=0.0), where(c, cands)) for c in els]

    async def _like_miss(self, target: str, why: str = "", cands: list[dict] | None = None) -> None:
        """Whose Like is never guessed; the ones that show are listed, for the
        user to pick one by its number."""
        cands = cands if cands is not None else await self._read() or []
        outside = outside_page(cands, [])
        els = [c for c in cands if web_targets.reaction(c) == "like" and id(c) not in outside and c.get("w", 0) > 0]
        els.sort(key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
        self.likes = self._listed(els[:MAX_OPTIONS], cands)
        return self._miss(target, why, "like")

    def _offer(self, target: str, els: list[dict], cands: list[dict], kind: str, why: str) -> None:
        """Miss, and list `els` for the model that heard the user: it picks
        one of the controls there are, not another description of one."""
        els = sorted(els, key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))[:MAX_OPTIONS]
        self.options = self._listed(els, cands)
        return self._miss(target, why, kind)

    def _miss(self, target: str, why: str = "", kind: str = "") -> None:
        """Nothing to click. `why` (for the model, never the run log) is read
        once with `why_missed`."""
        self.kind = kind
        self.stats["miss"] += 1
        if len(self._why) >= 16:
            self._why.clear()
        self._why[target] = why
        return None

    def why_missed(self, target: str) -> str:
        return self._why.pop(target, "")

    def _found(self, c: dict, via: str, t0: float, score: float, cands: list[dict] | None = None) -> Found:
        x, y = click_point(c, cands)
        return Found(
            x,
            y,
            describe(c),
            via,
            (time.perf_counter() - t0) * 1000,
            score,
            c.get("role", ""),
            c,
            peers=named_like(c, cands or []),
        )

    async def _choose(self, target: str, cands: list[dict], sure: float = 0.5) -> dict | None:
        """The control the text-only choice picks, None below `sure`."""
        if self.chooser is None:
            return None
        from ..decide.base import Question

        usable = [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0]
        if not usable:
            return None
        if len(usable) > self.max_choices:
            # The closest by name and role, not the first in the tree (on a web
            # page those are the browser's own tabs and toolbar).
            near = closeness(target, usable)
            ranked = sorted(enumerate(usable), key=lambda ic: (-near[id(ic[1])], ic[0]))
            usable = [c for _, c in ranked[: self.max_choices]]
        # Reading order, numbered, so "second" and "below X" are answerable.
        usable.sort(key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
        options = [
            f"{i + 1}. {describe(c)}" + (f" = {c['value'][:40]!r}" if c.get("value") else "")
            for i, c in enumerate(usable)
        ]
        options.append("none of these")
        q = Question(
            name="target",
            kind="choice",
            instructions=f"Elements of the app on screen, in reading order (top to bottom). Which one does the user mean by: {target!r}?",
            options=options,
        )
        try:
            async with asyncio.timeout(CHOOSE_TIMEOUT_S):
                answers = await self.chooser.decide([q])
        except Exception:
            return None
        a = answers[0] if answers else None
        if a is None or not a.choice or a.choice == "none of these":
            return None
        p = (a.probabilities or {}).get(a.choice, a.confidence if a.confidence is not None else 1.0)
        if p is not None and p < sure:
            return None
        return usable[options.index(a.choice)] if a.choice in options else None

    async def _ground(self, target: str, frame: Frame) -> tuple[int, int] | None:
        try:
            async with asyncio.timeout(GROUND_TIMEOUT_S):
                return await self.grounder.locate(target, frame)
        except Exception as exc:
            self.limited = self.limited or getattr(exc, "status", None) == 429
            return None

    async def _matching_table(self, target: str, previous: ElementTable | None) -> None:
        while True:
            previous = await self.elements.next_table(previous)
            if match_ax(target, list(previous.elements.values())):
                return

    async def _wait_for_retry(self, target: str, previous: ElementTable | None, delay: float, seq: int) -> None:
        """Wait up to `delay` for a reason to query AX again: a pushed table
        that matches (never act on its coordinates) or a changed screen frame
        after `seq` (public #71: the control usually appears with the frame,
        so the retry runs then instead of at the end of a fixed delay)."""
        waits = []
        if self.elements is not None:
            waits.append(self._matching_table(target, previous))
        if self.ring is not None:
            waits.append(self.ring.wait_for(lambda f: f.seq > seq and f.changed, timeout=delay))
        if not waits:
            await asyncio.sleep(delay)
            return
        tasks = [asyncio.ensure_future(w) for w in waits]
        try:
            # The table can be truncated or the client may not push one: the delay still bounds the wait.
            await asyncio.wait(tasks, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _read(self) -> list[dict] | None:
        try:
            return await self.ax_query() if self.ax_query is not None else None
        except Exception:
            return None

    async def _still_there(self, f: Found, target: str) -> Found | None:
        """A control a model took seconds to pick, where it is now."""
        f.target = target
        return await self.again(f, still=True, scrolled=False)

    async def again(self, f: Found, *, still: bool, scrolled: bool) -> Found | None:
        """Where a target found earlier is now. A page scrolls, a menu closes:
        its old point is some other control. `still`: nothing changed on
        screen since. `scrolled`: the page may have moved under it."""
        if f.control is not None:
            return f  # the client checks this one again itself
        query = self.ax_query
        if f.element is None or query is None:
            return f if still else await self.find(f.target, wait_s=0)
        name = visible_name(f.element)
        terms = [t for t in dict.fromkeys(words(name)) if len(t) <= 64][:8]
        try:
            cands = await self.ax_search(terms) if terms and self.ax_search is not None else await query()
        except Exception:
            cands = None
        if cands is None:
            return f if still else None
        alike = [c for c in cands if shape(c) == shape(f.element) and c.get("w", 0) > 0 and c.get("h", 0) > 0]
        same = [c for c in alike if visible_name(c) == name and (name or box(c) == box(f.element))]
        # Only its count changed ("34 Likes. Like") and it did not move.
        if not same and not scrolled and web_targets.reaction(f.element):
            same = [c for c in alike if box(c) == box(f.element)]
        here = [c for c in same if box(c) == box(f.element)]
        if len(same) == 1:
            c = same[0]
        elif here and not scrolled and frozenset(map(box, same)) == f.peers:
            c = here[0]
        elif same:
            # Several with its name and the page moved, or a row went and the
            # rest closed up: which was it?
            return self._miss(f.target, "The page moved and several controls have that name. Ask which one")
        else:
            return self._miss(f.target)  # gone: nothing else is what was found
        x, y = click_point(c, cands)
        return replace(f, x=x, y=y, element=c, peers=frozenset(map(box, same)))

    async def reach(self, target: str, reveal: Reveal) -> Found | None:
        """A control further up or down the page: the page scrolls to it, and
        it counts once it stands still. None with a `kind`: why not; with none,
        the page has no such control."""
        t0 = time.perf_counter()
        name = page_name(target)
        if not name or len(name) > 200 or web_targets.clean(name) in ("like", "unlike"):
            return None  # whose Like it is, is asked elsewhere
        changes = self.ring.changes if self.ring is not None else 0
        n = await reveal(name)
        if not n:
            return None
        if n > 1:
            why = f"Nothing in view has that name, but {n} controls further along the page do. Ask which one"
            return self._miss(target, why, "twins")
        terms = [t for t in dict.fromkeys(words(name)) if len(t) <= 64][:8]
        last = None
        while (spent := time.perf_counter() - t0) < REACH_S:
            try:
                rows = await (self.ax_search(terms) if terms and self.ax_search else self.ax_query()) or []
            except Exception:
                rows = []
            here = [c for c in rows if role_of(c) in BUTTON_ROLES | TEXT_ROLES and same_name(c, name)]
            here = [c for c in here if c.get("w", 0) > 0 and c.get("h", 0) > 0]
            now = box(here[0]) if len(here) == 1 else None
            # The picture the safety check sees should show it too, if one comes.
            pictured = self.ring is None or self.ring.changes != changes or spent > REACH_FRAME_S
            if now is not None and now == last and pictured:
                if here[0].get("enabled") is False:
                    return self._miss(target, "That control is disabled", "disabled")
                self.stats["ax"] += 1
                return replace(self._found(here[0], "ax", t0, 1.0, rows), target=target)
            last = now
            await asyncio.sleep(REACH_LOOK_S)
        return self._miss(target, "The page has it further along, but it did not come into view. Scroll to it", "far")

    async def find(
        self, target: str, *, wait_s: float = 1.5, names_only: bool = False, reveal: Reveal | None = None
    ) -> Found | None:
        """AX first (retrying briefly: the element may be about to appear),
        then the grounder. `names_only`: ask no model, for a target that is
        not worth seconds. `reveal`: the page may be scrolled to it."""
        early = _Early()
        if names_only:
            cands = await self._read() or []
            m = best_match(target, cands)
            return self._found(m.el, "ax", time.perf_counter(), m.score, cands) if m and m.score >= WEAK else None
        self.limited, self.kind, self.options, self.likes = False, "", [], []
        try:
            return await self._find(target, wait_s, early, reveal)
        finally:
            early.cancel()

    def _start_early(self, early: _Early, target: str) -> None:
        """Ask the grounder during the wait for a control to appear: it takes
        seconds, and its answer counts only while the screen stays as it was.
        Asked at the second look that finds nothing on an unchanged screen:
        a call for a screen still loading would be spent for nothing."""
        if self.grounder is None or self.ring is None:
            return
        changes = self.ring.changes  # before the frame: a newer frame only costs a second call
        frame = self.frame()
        settled, early.seen = early.seen == changes, changes
        if frame is not None and settled and early.changes != changes and early.calls < EARLY_CALLS:
            early.cancel()
            early.calls += 1
            early.changes, early.frame = changes, frame
            early.task = asyncio.ensure_future(self._ground(target, frame))

    async def _find(self, target: str, wait_s: float, early: _Early, reveal: Reveal | None = None) -> Found | None:
        t0 = time.perf_counter()
        request = web_targets.request(target, live=True)
        desktop_request = None
        scoped = False  # "Download for Invoice 24": a name alone does not say which
        if request and self.control_query:
            try:
                control = await self.control_query(request)
            except web_targets.NoDocument:
                if request.x_only or request.label == "like":
                    return await self._like_miss(target)
                if not request.scope:
                    desktop_request = request
                    target = f"{request.label} {request.role}".strip()
            except instant.InstantError as e:
                if request.x_only or request.label == "like":
                    return await self._like_miss(target, str(e))  # never guess whose Like
                # No button is called exactly that ("subscribe" for "Subscribe
                # now"): look for it as for any other target. On 22 Dec 2026
                # stopping here failed 17 of 23 clicks.
                scoped = bool(request.scope)
            else:
                self.stats["ax"] += 1
                el = control.table.elements[control.number]
                return Found(
                    *control.point,
                    describe(el),
                    "ax",
                    (time.perf_counter() - t0) * 1000,
                    role=el["role"],
                    control=control,
                )
        deadline = t0 + wait_s
        cands: list[dict] | None = None
        shown = self.frame()
        view = (0.0, float(shown.height)) if shown is not None else None
        terms: list[str] = []
        if self.ax_search is not None:
            # Send only bounded name hints. Keep ordinals and roles in the
            # resolver, which always makes the final choice on a fresh result.
            hints = (
                SYNONYMS.get(t, t) for t in words(target) if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS
            )
            terms = list(dict.fromkeys(t for t in hints if len(t) <= 64))[:8]
        while self.ax_query is not None:
            # A table can arrive while the client is answering ax.query.
            previous = self.elements.latest if self.elements is not None else None
            seq = self.ring.seq if self.ring is not None else 0  # a frame during the query wakes the retry
            last = cands
            cands = await self.ax_search(terms) if terms and self.ax_search is not None else await self.ax_query()
            if cands is None:  # client cannot answer AX queries
                break
            if request and request.label == "like":
                like = like_match(request, cands, view)
                if isinstance(like, str):
                    return await self._like_miss(target, like, cands)
                if like is not None:
                    self.stats["ax"] += 1
                    return self._found(like, "ax", t0, 1.0, cands)
            elif scoped and cands != last and (m := self._in_scope(request, cands, view)):
                if len(m) == 1:
                    self.stats["ax"] += 1
                    return self._found(m[0], "ax", t0, 0.9, cands)
                return self._offer(target, m, cands, "twins", f"{len(m)} controls have that name")
            # A retry still reads the live tree. Only skip scoring the same
            # miss twice within this one lookup, never cache a click point.
            elif cands != last and (m := best_match(target, cands, view=view)) and m.score >= WEAK:
                fits = [m.el, *m.rivals]
                if m.twins:
                    # The same name twice: no name or model can tell them apart.
                    why = f"{len(fits)} controls have that name" if not m.more else "Several controls fit"
                    return self._offer(target, [*fits, *m.more], cands, "twins", why)
                c, via, s = m.el, "ax", m.score
                if m.rivals or m.unasked_risk(target):
                    c = await self._choose(target, fits, sure=SURE)
                    if c is None:
                        close = list(dict.fromkeys(short_name(x) for x in fits[:3]))
                        return self._offer(target, fits, cands, "close", "It could be " + " or ".join(close))
                    via, s = "ax+choice", 0.8
                found = self._found(c, via, t0, s, cands)
                if via != "ax" and (found := await self._still_there(found, target)) is None:
                    return None
                self.stats["ax_choice" if via == "ax+choice" else "ax"] += 1
                if (
                    desktop_request
                    and web_targets.name(c) == desktop_request.label
                    and role_of(c) in ("AXButton", "AXLink")
                    and not any(o.get("role") in ("document", "AXWebArea") for o in cands)
                ):
                    found.desktop_request = desktop_request
                return found
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                break
            if not (request and request.label == "like"):
                self._start_early(early, target)
            await self._wait_for_retry(target, previous, min(AX_POLL_S, remaining), seq)
        if request and request.label == "like":
            # A Like nobody could name is never guessed from the choice or the pixels.
            return await self._like_miss(target, "", cands)
        if reveal is not None and cands is not None:
            # Out of view under exactly that name beats a guess at what shows.
            found = await self.reach(target, reveal)
            if found is not None and request and not scoped and self.control_query:
                # Bound by the client where it can be: it checks it again as it presses.
                with contextlib.suppress(instant.InstantError):
                    control = await self.control_query(request)
                    x, y = control.point
                    return replace(found, x=x, y=y, control=control)
            if found is not None or self.kind:
                return found
        # Both fallbacks at once, so a miss costs the slower of them, not
        # their sum (8 to 15 s in a run of 21 Dec 2026): the text-only choice
        # over the AX table answers first and wins when it picks; the
        # grounder's point on the frame is used only when it does not.
        frame = self.frame()
        # The choice reads names only: it cannot tell which row "Download" is in.
        ask = cands and self.chooser is not None and not scoped
        choose = asyncio.ensure_future(self._choose(target, cands)) if ask else None
        if early.task is not None and early.changes == self.ring.changes:
            frame, ground = early.frame, early.task
        else:
            early.cancel()  # it looked at a screen that is gone
            ground = (
                asyncio.ensure_future(self._ground(target, frame))
                if self.grounder is not None and frame is not None
                else None
            )
        try:
            if choose is not None:
                c = await choose
                if c is not None and (twins := self._twins(c, cands)) and wanted(target, cands).ordinal is None:
                    return self._offer(target, twins, cands, "twins", f"{len(twins)} controls have that name")
                if c is not None:
                    found = await self._still_there(self._found(c, "ax+choice", t0, 0.8, cands), target)
                    self.stats["ax_choice"] += found is not None
                    return found
            near = closeness(target, cands) if cands else {}
            close = sorted((c for c in cands or [] if near[id(c)] >= NEAR_ENOUGH), key=lambda c: -near[id(c)])
            if ground is not None and close:
                # Controls that nearly fit can be offered now: the user picks
                # one sooner than the screenshot model answers (5 to 8 s).
                await asyncio.wait([ground], timeout=GROUND_WITH_OPTIONS_S)
                pt = ground.result() if ground.done() else None
            else:
                pt = await ground if ground is not None else None
            if pt:
                # The answer took seconds: read the controls as they are now.
                now = await self._read() if cands else None
                c = snap(pt, now or [], (frame.width, frame.height))
                if c is not None:
                    if Match(c, 0.7, []).unasked_risk(target):
                        # A guess from pixels never presses "Delete" unasked.
                        return self._offer(target, [c], now or [], "risky", f"The closest is {short_name(c)}")
                    if scoped and (twins := self._twins(c, now or [])):
                        return self._offer(target, twins, now or [], "twins", f"{len(twins)} controls have that name")
                    pt = click_point(c, now)
                self.stats["grounder"] += 1
                return Found(
                    pt[0],
                    pt[1],
                    describe(c) if c is not None else target,
                    f"grounder:{self.grounder.name}",
                    (time.perf_counter() - t0) * 1000,
                    0.7,
                    c.get("role", "") if c is not None else "",
                    c,
                    peers=named_like(c, now or []) if c is not None else frozenset(),
                )
        finally:
            for task in (choose, ground):
                if task is not None and not task.done():
                    task.cancel()
        why, kind = (LIMITED, "limit") if self.limited else ("", "")
        return self._offer(target, close[:4], cands, kind, why) if close else self._miss(target, why, kind)

    def _in_scope(self, request: web_targets.Request, cands: list[dict], view) -> list[dict]:
        """ "Download for Invoice 24": of several controls with that name, the
        one whose row says "Invoice 24"; all of them when no single one does."""
        m = best_match(f"{request.label} {request.role}".strip(), cands, view=view)
        fits = [m.el, *m.rivals] if m else []
        said = {w for w in words(request.scope) if w not in STOP and w not in ITEM_WORDS}
        if len(fits) < 2 or not said or said & ORDINALS.keys():
            return []
        there = [c for c in fits if said <= set(words(where(c, cands)))]
        return there if len(there) == 1 else fits

    def _twins(self, c: dict, cands: list[dict]) -> list[dict]:
        """Every control with this one's role and name, itself included, when
        there are others."""
        key = (role_of(c), visible_name(c))
        same = [x for x in cands if (role_of(x), visible_name(x)) == key and x.get("w", 0) > 0 and x.get("h", 0) > 0]
        apart = [x for x in same if x is c or not _overlaps(x, c)]
        return apart if len(apart) > 1 else []
