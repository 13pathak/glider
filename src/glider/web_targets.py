"""Local web control lookup for Windows Drive. No page text goes to the planner.

A query's numbering is actionable only when the client explicitly supplies a
one-use table. Only a single matched button or link is passed to the gate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .commands import Command, Rejected, parse_line
from .elements import ElementTable, parse_table
from .instant import InstantError
from .types import Frame

_ORDER = "first second third fourth fifth sixth seventh eighth ninth tenth".split()
_ORDINAL = r"top|bottom|last|" + "|".join(_ORDER) + r"|[1-9]\d?(?:st|nd|rd|th)?"
_LIKE = re.compile(r"(?:[\d,.]+[km]?\s+likes?[.,]?\s+)?(like|unlike|liked|undo like)\.?", re.I)
_HANDLE = re.compile(r"@[a-z0-9_]{1,15}", re.I | re.ASCII)
_SITE = re.compile(r"(?:https://)?(?:www\.|mobile\.)?(?:x|twitter)\.com(?:/[^ ]*)?", re.I)
_ITEM = r"post|tweet|article|row|item|card|result|product"
# A Like whose item needs no reading: none named, "this post", "second post".
PLAIN_ITEM = re.compile(rf"(?:(?:this|that|it)(?: (?:{_ITEM}))?|(?:{_ORDINAL})(?: visible)? (?:{_ITEM}))?")
AMBIGUOUS = "Which item? Give its position, author or a few words from it."
# One item is "the one on screen" when it shows this many times more than any other.
CLEAR_ITEM = 1.5
_UNAVAILABLE = "I couldn't verify that control. Bring the item and its button into view."
UNVERIFIED = "I pressed Like once but couldn't verify the result. Please check the post."
ALREADY = "That post is already liked."


# Extra lookups for a local shortcut should yield to the planner promptly
# when the accessibility tree is slow. Never time out an actual press here.
SHORTCUT_TIMEOUT_S = 0.4


class NoDocument(InstantError):
    """The client found desktop UI instead of a web document."""


def clean(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").split())


def name(c: dict) -> str:
    return clean(c.get("title") or c.get("label") or "")


def address_bar(label: str) -> bool:
    """A browser toolbar label, not a field like 'Email address' in an app
    that also embeds a web document. Never use the field's value here."""
    return bool(
        re.fullmatch(
            r"address(?: and search)? bar|search(?: with .+)? or enter (?:an? )?(?:web )?address", clean(label)
        )
    )


def reaction(c: dict) -> str | None:
    # A metric such as "12 Likes" alone is not the Like action.
    m = _LIKE.fullmatch(name(c)) if c.get("role") in ("button", "AXButton") else None
    return ("like" if m[1] == "like" else "liked") if m else None


@dataclass(frozen=True)
class Request:
    label: str
    scope: str = ""
    role: str = ""
    x_only: bool = False
    kind = "web_control"

    @property
    def terms(self) -> list[str]:
        hints = ["address", "like", "unlike"]
        hints += re.findall(r"[a-z0-9]{1,64}", self.label + " " + self.scope)
        return list(dict.fromkeys(hints))[:8]


def request(text: str, *, live: bool = False) -> Request | None:
    """Recognize direct actions. Never discard qualifiers after a button name."""
    if len(text) > 500 or "\n" in text:
        return None
    text = clean(text).rstrip(".!?")
    text = re.sub(r"^(?:(?:hey )?glider,? |please |can you |could you )+", "", text)
    text = re.sub(r",? please$", "", text)
    site = re.search(r" on (?:x(?:\.com)?|twitter(?:\.com)?)$", text)
    if site:
        text = text[: site.start()]
    action = re.match(r"(?:click(?: on)?|tap|press) ", text)
    if action:
        text = text[action.end() :]
    text = text.removeprefix("the ")
    if live:
        text = re.sub(r"^heart (?:icon|button)\b", "like button", text)
    if m := re.fullmatch(rf"({_ORDINAL}) like(?: button)?", text):
        return Request("like", m[1] + " post", "button", bool(site)) if live or action else None
    if m := re.fullmatch(r"like(?: button| icon)?(?: (.+))?", text):
        scope = m[1] or ""
        if not live and not action and not re.search(r"\b(post|tweet|this|that|it)\b|@", scope):
            return None
        scope = re.sub(r"^(?:on|for|of|under|below) ", "", scope)
        scope = re.sub(r"^(?:the|a) ", "", scope)
        return Request("like", scope, "button", bool(site))
    if not (action or live) or re.search(r"\b(?:then|and|after|before|if|until)\b|[;]", text):
        return None
    parts = re.split(r" (?:next to|beside|under|on|in|for|from) (?:the )?", text, maxsplit=1)
    label, scope = parts[0], parts[1] if len(parts) == 2 else ""
    role = re.search(r" (button|link)$", label)
    if role:
        label = label[: role.start()]
    elif not scope and not label.startswith(('"', "“", "'")):
        # Keep pointer clicks, key chords and field descriptions on their own paths.
        if (
            not action
            or action[0] == "press "
            or re.search(r"\b(?:it|here|there|that|this|tab|bar|field|box|menu|icon|folder|file|window)$", label)
        ):
            return None
    # "17 comments" is a link's name; "17th comments" would be the 17th one.
    if (m := re.fullmatch(rf"({_ORDINAL}) (.+)", label)) and not m[1].isdigit():
        if scope:
            return None
        scope, label = m[1] + " item", m[2]
    label = label.strip("\"'“”")
    if not label or len(label) > 100:
        return None
    return Request(label, scope, role[1] if role else "", bool(site))


def contains(box: dict, x: int, y: int) -> bool:
    return box["x"] <= x < box["x"] + box["w"] and box["y"] <= y < box["y"] + box["h"]


def center(c: dict) -> tuple[int, int]:
    return c["x"] + c["w"] // 2, c["y"] + c["h"] // 2


@dataclass
class Target:
    request: Request
    table: ElementTable
    number: int
    identity: tuple
    liked: bool

    @property
    def line(self) -> str:
        return f"press #{self.number}"

    @property
    def point(self) -> tuple[int, int]:
        return center(self.table.elements[self.number])


@dataclass
class Item:
    box: dict
    elements: list[dict]

    @property
    def text(self) -> tuple[str, ...]:
        return tuple(
            name(c) for c in [self.box, *self.elements] if c["role"] in ("row", "cell", "text", "link") and name(c)
        )

    def author(self, who: str) -> bool:
        # An @mention lower in the body must never identify the author.
        links = [c for c in self.elements if c["role"] == "link"]
        handles = [c for c in links if _HANDLE.fullmatch(name(c))]
        if len(handles) != 1:
            return False
        h = handles[0]
        if any(c["role"] == "text" and c["y"] + c["h"] <= h["y"] and name(c) for c in self.elements):
            return False
        return any(name(c) == who and abs(c["y"] - h["y"]) < h["h"] for c in links)


def on_screen(items: list[Item], doc: dict) -> Item | None:
    """The item the user is looking at: the one that shows most of itself in
    the page, only when no other comes close."""
    top, bottom = doc["y"], doc["y"] + doc["h"]
    shown = [max(0, min(i.box["y"] + i.box["h"], bottom) - max(i.box["y"], top)) for i in items]
    best, second = sorted(shown, reverse=True)[:2]
    return items[shown.index(best)] if best >= CLEAR_ITEM * max(second, 1) else None


def choose(scope: str, items: list[Item], pointer: tuple[int, int] | None, doc: dict | None = None) -> Item:
    """Count items, including disabled, missing and already-pressed actions."""
    if not items:
        raise InstantError(_UNAVAILABLE)
    if (
        doc
        and len(items) > 1
        and re.fullmatch(rf"(?:(?:this|that|it)(?: (?:{_ITEM}))?)?", scope)
        and not (scope and pointer)
        and (item := on_screen(items, doc))
    ):
        return item
    if m := re.fullmatch(rf"(?:({_ORDINAL})(?: visible)? (?:{_ITEM})|(?:{_ITEM}) (?:number )?#?({_ORDINAL}))", scope):
        if any(
            a.box["y"] + a.box["h"] > b.box["y"] + 1 and a.box["x"] + a.box["w"] > b.box["x"]
            for a, b in zip(items, items[1:])
        ):
            raise InstantError(AMBIGUOUS)
        word = m[1] or m[2]
        if word in ("last", "bottom"):
            return items[-1]
        if word == "top":
            return items[0]
        n = _ORDER.index(word) + 1 if word in _ORDER else int(re.match(r"\d+", word)[0])
        if n > len(items):
            raise InstantError("That item isn't visible. Scroll it into view and try again.")
        return items[n - 1]
    if re.fullmatch(rf"(?:this|that|it)(?: (?:{_ITEM}))?", scope):
        if pointer:
            items = [i for i in items if contains(i.box, *pointer)]
    elif m := re.fullmatch(r"(?:([^']+)'s (?:post|tweet)|(?:post|tweet) (?:by|from|of) (.+)|(@\w+))", scope):
        items = [i for i in items if i.author(m[1] or m[2] or m[3])]
    elif scope and not re.fullmatch(_ITEM, scope):
        phrase = re.sub(rf"^(?:{_ITEM}) (?:about |saying |that says |with (?:the )?(?:text )?)?", "", scope)
        phrase = re.sub(rf" (?:{_ITEM})$", "", phrase).strip("\"'“”")
        if not phrase:
            raise InstantError(AMBIGUOUS)
        pattern = re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)")
        items = [i for i in items if any(pattern.search(t) for t in i.text)]
    if len(items) != 1:
        raise InstantError(AMBIGUOUS if items else "I couldn't find that item on the page.")
    return items[0]


class Page:
    """One snapshot of one visible document. Ephemeral, never added to model context."""

    def __init__(self, reply: dict, frame: Frame):
        rows = reply.get("elements")
        if isinstance(rows, list) and rows and all(isinstance(r, dict) and r.get("role") != "document" for r in rows):
            raise NoDocument(_UNAVAILABLE)
        if not reply.get("table") or reply.get("frame") != [frame.width, frame.height]:
            raise InstantError(_UNAVAILABLE)
        try:
            self.table = parse_table(dict(reply, frame_seq=frame.seq))
        except ValueError as exc:
            raise InstantError(_UNAVAILABLE) from exc
        elements = list(self.table.elements.values())
        docs = [c for c in elements if c["role"] == "document"]
        if len(docs) != 1:
            raise InstantError(_UNAVAILABLE)
        self.doc = docs[0]
        self.used = False
        self.page = [c for c in elements if contains(self.doc, *center(c))]
        self.addresses = [
            c.get("value", "")
            for c in elements
            if c["role"] in ("field", "combobox") and address_bar(name(c)) and not contains(self.doc, *center(c))
        ]
        # parse_table omits rectangles whose centres are outside the screenshot.
        # A partially visible row still counts even when its centre is clipped.
        self.boxes = sorted(
            (
                b
                for b in reply["elements"]
                if b["role"] in ("row", "cell", "article")
                and b["w"] > 0
                and b["h"] > 0
                and b["y"] < self.doc["y"] + self.doc["h"]
                and b["y"] + b["h"] > self.doc["y"]
                and self.doc["x"] <= center(b)[0] < self.doc["x"] + self.doc["w"]
            ),
            key=lambda b: (b["y"], b["x"]),
        )

    def select(self, req: Request, pointer: tuple[int, int] | None = None) -> Target:
        if req.x_only and (len(self.addresses) != 1 or not _SITE.fullmatch(self.addresses[0])):
            raise InstantError("Open X in the foreground browser and show its address bar.")
        like = req.label == "like"
        controls = [
            c
            for c in self.page
            if c["role"] in ("button", "link")
            and (not req.role or c["role"] == req.role)
            and (reaction(c) if like else name(c) == req.label)
        ]
        scope = req.scope
        boxes = self.boxes
        if re.search(r"\b(post|tweet|article)\b", scope) or like:
            boxes = [b for b in boxes if b["role"] == "article"] or [b for b in boxes if b["role"] == "row"]
        elif "row" in scope.split():
            boxes = [b for b in boxes if b["role"] == "row"]
        else:
            boxes = [b for b in boxes if b["role"] != "cell"] or boxes
        identity = ()
        if scope or like:
            items = [Item(b, [c for c in self.page if contains(b, *center(c))]) for b in boxes]
            item = choose(scope, items, pointer, self.doc)
            controls = [c for c in controls if contains(item.box, *center(c))]
            identity = (tuple(self.addresses), item.box["x"], item.box["y"], item.text)
            if not item.text:
                raise InstantError(_UNAVAILABLE)
        if len(controls) != 1:
            raise InstantError(AMBIGUOUS if controls else _UNAVAILABLE)
        c = controls[0]
        if (scope or like) and sum(contains(box, *center(c)) for box in boxes) != 1:
            # A quoted post or a nested list can make an outer label appear
            # to own the inner action. A rectangle alone cannot resolve that.
            raise InstantError(AMBIGUOUS)
        if c.get("enabled") is False:
            raise InstantError("That control is disabled.")
        n = next(n for n, el in self.table.elements.items() if el is c)
        table = ElementTable(self.table.table, self.table.frame_seq, self.table.width, self.table.height, {n: c})
        return Target(req, table, n, identity, like and reaction(c) == "liked")

    def ground(self, cmd: Command) -> Command | Rejected:
        """Bind a planner click to a named web control before the safety check."""
        if cmd.verb == "el_press":
            x, y = center(cmd.args["element"])
        elif cmd.verb == "click" and cmd.args.get("button") == "left" and cmd.args.get("count") == 1:
            x, y = cmd.args["x"], cmd.args["y"]
        else:
            return cmd
        hits = [c for c in self.page if c["role"] in ("button", "link") and name(c) and contains(c, x, y)]
        if not hits:
            return cmd
        if self.used:
            return Rejected(cmd.raw, "Wait for a new screen before clicking another control.")
        c = hits[0]
        if cmd.verb == "el_press" and (
            name(cmd.args["element"]) != name(c) or cmd.args["element"]["role"] != c["role"]
        ):
            return Rejected(cmd.raw, "The control changed. Check a fresh screen.")
        if (
            len(hits) != 1
            or reaction(c)
            or sum(other["role"] == c["role"] and name(other) == name(c) for other in self.page) > 1
        ):
            return Rejected(
                cmd.raw, "Repeated or toggle control. Ask for the button name and its item in a direct click request."
            )
        n = next(n for n, el in self.table.elements.items() if el is c)
        self.used = True
        return parse_line(f"press #{n}", elements=self.table, index=cmd.index)
