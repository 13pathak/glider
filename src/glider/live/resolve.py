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
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


@dataclass
class Found:
    x: int
    y: int
    label: str
    via: str  # "ax" | "grounder:<name>"
    ms: float
    score: float = 1.0
    role: str = ""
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
    nw = words(name)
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


def match_ax(target: str, candidates: list[dict], threshold: float = 0.5) -> tuple[dict, float] | None:
    """Best AX candidate for a description, with ordinals ("second result")."""
    request = web_targets.request(target, live=True)
    if request and request.label == "like":
        # A qualified Like needs the item's context, not name similarity.
        outside = outside_page(candidates, [])
        buttons = [
            c
            for c in candidates
            if id(c) not in outside and web_targets.reaction(c) and c.get("w", 0) > 0 and c.get("h", 0) > 0
        ]
        if (
            request.scope
            or len(buttons) != 1
            or buttons[0].get("enabled") is False
            or web_targets.reaction(buttons[0]) != "like"
        ):
            return None
        return buttons[0], 1.0
    toks = words(target)
    ordinal = next((ORDINALS[t] for t in toks if t in ORDINALS), None)
    roles: set[str] | None = None
    for t in toks:
        if t in ROLE_WORDS:
            roles = (roles or set()) | ROLE_WORDS[t]
    content = [t for t in toks if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS]
    chrome = outside_page(candidates, toks)
    # A control outside the page counts half: what the user names is almost
    # always on the page.
    scored = [(score_candidate(content, roles, c) * (0.5 if id(c) in chrome else 1.0), c) for c in candidates]
    scored = [(s, c) for s, c in scored if s > 0]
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
        s, c = max(
            scored,
            key=lambda sc: (
                sc[0],
                round(name_fit(content, sc[1]), 3),
                bool(sc[1].get("layer")),
                -max(sc[1].get("w", 0), 0) * max(sc[1].get("h", 0), 0),
                -sc[1].get("y", 0),
            ),
        )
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
            async with asyncio.timeout(6):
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
        terms: list[str] = []
        if self.ax_search is not None:
            # Send only bounded name hints. Keep ordinals and roles in the
            # resolver, which always makes the final choice on a fresh result.
            hints = (t for t in words(target) if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS)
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
            m = match_ax(target, cands) if cands != last else None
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
            return None
        if cands and self.chooser is not None:
            c = await self._choose(target, cands)
            if c is not None:
                self.stats["ax_choice"] += 1
                return self._found(c, "ax+choice", t0, 0.8, cands)
        frame = self.frame()
        if self.grounder is not None and frame is not None:
            try:
                async with asyncio.timeout(15):
                    pt = await self.grounder.locate(target, frame)
            except Exception:
                pt = None
            if pt:
                self.stats["grounder"] += 1
                return Found(
                    pt[0], pt[1], target, f"grounder:{self.grounder.name}", (time.perf_counter() - t0) * 1000, 0.7
                )
        self.stats["miss"] += 1
        return None
