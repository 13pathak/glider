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
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .. import instant, web_targets
from ..capture.ring import FrameRing
from ..commands import POINTER, Command, parse_line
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
    # The AX element it was found as (None from the grounder): the safety
    # check names the control a click lands on with it when the client sends
    # no element table (Drive across apps).
    element: dict | None = None
    control: web_targets.Target | None = None
    desktop_request: web_targets.Request | None = None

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
    page = any(role_of(c) in PAGE_ROLES for c in candidates)
    return page and any(
        role_of(c) in FIELD_ROLES | {"AXComboBox"} and "address" in candidate_text(c).lower() for c in candidates
    )


def name_fit(target_words: list[str], c: dict) -> float:
    """How much of the control's own name the description covers: "New tab"
    fits "new tab button" fully, "New Tab Redirect" two thirds. Breaks ties
    so an exact name beats a longer one that also contains the words."""
    name = next((str(c[k]) for k in ("title", "label", "placeholder") if c.get(k)), "")
    # Counts are not words of the name: "1234 Likes. Like" fits "like" as
    # well as a plain "Like" does, so a count never picks the post.
    nw = [w for w in words(name) if not _has_digit(w)]
    if not nw or not target_words:
        return 0.0
    tw = set(target_words)
    return sum(1 for w in nw if w in tw) / len(nw)


def role_of(c: dict) -> str:
    role = c.get("role", "")
    return CLIENT_ROLES.get(role, role)


def candidate_text(c: dict) -> str:
    return " ".join(str(c.get(k) or "") for k in ("title", "label", "placeholder", "id", "value"))


def describe(c: dict) -> str:
    name = next((c[k] for k in ("title", "label", "placeholder", "id") if c.get(k)), "")
    return f"{c.get('role', '')} '{name}'".strip()


def score_candidate(target_words: list[str], roles: set[str] | None, c: dict) -> float:
    cw = set(words(candidate_text(c)))
    if not target_words:
        s = 0.6 if roles else 0.0
    else:
        hit = sum(
            1 for w in target_words if w in cw or any(x.startswith(w) or w.startswith(x) for x in cw if len(x) > 2)
        )
        s = hit / len(target_words)
    role = role_of(c)
    if roles:
        s = s + 0.3 if role in roles else s * 0.5
    if role == "AXStaticText":
        s *= 0.8
    elif role not in INTERACTIVE:
        s *= 0.6
    if c.get("w", 1) <= 0 or c.get("h", 1) <= 0:
        s = 0.0
    return min(s, 1.0)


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
    request = web_targets.request(target, live=True)
    if request and request.label == "like" and not web_targets.PLAIN_ITEM.fullmatch(request.scope):
        return None  # "Like for @bob" needs the item's context, not name similarity
    toks = [SYNONYMS.get(t, t) for t in words(target)]
    ordinal = next((ORDINALS[t] for t in toks if t in ORDINALS), None)
    roles: set[str] | None = None
    for t in toks:
        if t in ROLE_WORDS:
            roles = (roles or set()) | ROLE_WORDS[t]
    content = [t for t in toks if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS]
    chrome = outside_page(candidates, toks)

    def score_all(words_: list[str]) -> list[tuple[float, dict]]:
        # A control outside the page counts half: what the user names is
        # almost always on the page.
        scored = [(score_candidate(words_, roles, c) * (0.5 if id(c) in chrome else 1.0), c) for c in candidates]
        return [(s, c) for s, c in scored if s > 0]

    scored = score_all(content)
    # "Like this post": nothing is named "like" and "post" both (a Like
    # button's name never says "post"), so the item word goes and "like"
    # names the control. A control whose name has every word ("Add photos",
    # "Delete comment") keeps them all.
    core = [t for t in content if t not in ITEM_WORDS]
    if core and core != content and max((s for s, _ in scored), default=0.0) < ITEM_WORD_FIT:
        content = core
        scored = score_all(content)
    if not scored:
        return None
    best = max(s for s, _ in scored)
    if best < threshold:
        return None
    if ordinal is None:
        # Equal matches: the one whose own name the description covers best
        # ("New tab" over "New Tab Redirect"), then what sits in an open menu,
        # popover, sheet or dialog (it is on top; the one behind may be
        # covered), then the smallest (a box around many items carries all
        # their names, as Google Drive's file grid does, and its centre is
        # some other item), then the higher.
        def rank(sc: tuple[float, dict]) -> tuple:
            return (sc[0], round(name_fit(content, sc[1]), 3), bool(sc[1].get("layer")))

        s, c = max(
            scored,
            key=lambda sc: (
                *rank(sc),
                -max(sc[1].get("w", 0), 0) * max(sc[1].get("h", 0), 0),
                -sc[1].get("y", 0),
            ),
        )
        # The same control in several items (every post's Like): the one of
        # the item on screen, not the topmost, whose post has mostly
        # scrolled away above it.
        top = rank((s, c))
        same = [x for sx, x in scored if rank((sx, x)) == top and shape(x) == shape(c)]
        if len(same) >= REPEATED:
            pages = [p for p in candidates if role_of(p) in PAGE_ROLES and p.get("w", 0) * p.get("h", 0) > 0]
            if pages:
                page = max(pages, key=lambda p: p.get("w", 0) * p.get("h", 0))
                view = (page.get("y", 0), page.get("y", 0) + page.get("h", 0))
            if view is not None:
                c = item_view(same, view)
        return c, s
    # Ordinals: among good matches, keep the most common role (rows of
    # results rather than the heading that also says "results"), then count
    # in reading order.
    group = [(s, c) for s, c in scored if s >= best - 0.15]
    counts: dict[str, int] = {}
    for _, c in group:
        counts[role_of(c)] = counts.get(role_of(c), 0) + 1
    role = max(counts, key=lambda r: (counts[r], r in INTERACTIVE and r != "AXStaticText"))
    group = sorted((c for _, c in group if role_of(c) == role), key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
    if not group:
        return None
    i = len(group) - 1 if ordinal == -1 else ordinal - 1
    if i >= len(group):
        return None
    return group[i], best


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
AX_POLL_S = 0.25
# The fallbacks after the AX tree, run side by side. The grounder took 4.5 to
# 8 s when it found the target; past 7 s the lookup reports a miss so the
# model can name the target otherwise instead of waiting.
CHOOSE_TIMEOUT_S = 3.0
GROUND_TIMEOUT_S = 7.0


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
        self.stats = {"ax": 0, "ax_choice": 0, "grounder": 0, "miss": 0}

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
        )

    async def _choose(self, target: str, cands: list[dict]) -> dict | None:
        from ..decide.base import Question

        usable = [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0]
        if not usable:
            return None
        if len(usable) > self.max_choices:
            # The closest by name and role, not the first in the tree (on a web
            # page those are the browser's own tabs and toolbar).
            toks = words(target)
            roles: set[str] | None = None
            for t in toks:
                if t in ROLE_WORDS:
                    roles = (roles or set()) | ROLE_WORDS[t]
            content = [t for t in toks if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS]
            chrome = outside_page(usable, toks)
            ranked = sorted(
                enumerate(usable),
                key=lambda ic: (-score_candidate(content, roles, ic[1]) * (0.5 if id(ic[1]) in chrome else 1.0), ic[0]),
            )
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
        if p is not None and p < 0.4:
            return None
        return usable[options.index(a.choice)] if a.choice in options else None

    async def _ground(self, target: str, frame: Frame) -> tuple[int, int] | None:
        try:
            async with asyncio.timeout(GROUND_TIMEOUT_S):
                return await self.grounder.locate(target, frame)
        except Exception:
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

    async def find(self, target: str, *, wait_s: float = 1.5) -> Found | None:
        """AX first (retrying briefly: the element may be about to appear),
        then the grounder."""
        t0 = time.perf_counter()
        request = web_targets.request(target, live=True)
        desktop_request = None
        if request and self.control_query:
            try:
                control = await self.control_query(request)
            except web_targets.NoDocument:
                if request.x_only or request.label == "like":
                    self.stats["miss"] += 1
                    return None
                if not request.scope:
                    desktop_request = request
                    target = f"{request.label} {request.role}".strip()
            except instant.InstantError:
                self.stats["miss"] += 1
                return None  # never send an ambiguous web target to a pixel guesser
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
            # A retry still reads the live tree. Only skip scoring the same
            # miss twice within this one lookup, never cache a click point.
            m = match_ax(target, cands, view=view) if cands != last else None
            if m:
                c, s = m
                if (
                    role_of(c) in ("AXButton", "AXLink")
                    and not c.get("layer")
                    and not any(w in ORDINALS for w in words(target))
                ):
                    outside = outside_page(cands, words(target))
                    if any(
                        other is not c
                        and id(other) not in outside
                        and role_of(other) == role_of(c)
                        and web_targets.name(c)
                        and web_targets.name(other) == web_targets.name(c)
                        and other.get("w", 0) > 0
                        and other.get("h", 0) > 0
                        for other in cands
                    ):
                        self.stats["miss"] += 1
                        return None
                self.stats["ax"] += 1
                found = self._found(c, "ax", t0, s, cands)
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
            await self._wait_for_retry(target, previous, min(AX_POLL_S, remaining), seq)
        if request and request.label == "like":
            self.stats["miss"] += 1
            return None  # a Like nobody could name is never guessed from the choice or the pixels
        # Both fallbacks at once, so a miss costs the slower of them, not
        # their sum (8 to 15 s in a run of 21 Dec 2026): the text-only choice
        # over the AX table answers first and wins when it picks; the
        # grounder's point on the frame is used only when it does not.
        frame = self.frame()
        choose = asyncio.ensure_future(self._choose(target, cands)) if cands and self.chooser is not None else None
        ground = (
            asyncio.ensure_future(self._ground(target, frame))
            if self.grounder is not None and frame is not None
            else None
        )
        try:
            if choose is not None:
                c = await choose
                if c is not None:
                    self.stats["ax_choice"] += 1
                    return self._found(c, "ax+choice", t0, 0.8, cands)
            pt = await ground if ground is not None else None
            if pt:
                self.stats["grounder"] += 1
                return Found(
                    pt[0], pt[1], target, f"grounder:{self.grounder.name}", (time.perf_counter() - t0) * 1000, 0.7
                )
        finally:
            for task in (choose, ground):
                if task is not None and not task.done():
                    task.cancel()
        self.stats["miss"] += 1
        return None
