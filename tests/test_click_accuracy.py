"""Clicks that used to land on something else (22 Dec 2026): a name that only
shared a word, a close call decided by size, a ref from before a scroll, and
a point read off the screenshot."""

from __future__ import annotations

import asyncio

import pytest

from glider import web_targets as web
from glider.decide.base import Answer
from glider.live.agent import fail_kind
from glider.live.resolve import Resolver, best_match, match_ax, snap
from glider.types import Frame
from test_live_agent_refs import _session

FRAME = Frame(b"", 1900, 1000, 0.0)


def el(role: str, title: str, x: int, y: int, w: int = 80, h: int = 30, **kw) -> dict:
    return dict(role=role, title=title, x=x, y=y, w=w, h=h, **kw)


PAGE = [
    el("document", "Shop", 0, 100, 1900, 900),
    el("button", "Minimise", 1700, 5, 40, 30),
    el("button", "Cancel order", 300, 400),
    el("button", "Save draft", 500, 400),
    el("button", "Open", 700, 400, 90),
    el("button", "Info", 900, 400, 20, 20),
    el("link", "Delete account", 300, 600),
    el("button", "Menu", 40, 120, 44, 44),
    el("button", "Play", 600, 700, 60, 60),
    el("link", "Xbox deals", 800, 700),
    el("button", "Send feedback", 900, 800),
    el("field", "Search", 400, 120, 500, 40),
    el("button", "Download report", 1000, 650),
    el("text", "Invoice 240", 1000, 600),
]


@pytest.mark.parametrize(
    "said, name",
    [
        ("open button", "Open"),  # was Info, the smallest button
        ("menu button", "Menu"),
        ("the menu", "Menu"),
        ("submit order button", None),  # was Cancel order
        ("send message", None),  # was Send feedback
        ("delete photo", None),  # was Delete account
        ("cancel subscription", None),
        ("report abuse", None),
        ("x button", None),  # was Xbox deals
        ("search button", None),  # was the Search field
        ("Invoice 24", None),
        ("search field", "Search"),
        ("input field", "Search"),
        ("play video button", "Play"),
        ("save button", "Save draft"),
        ("download button", "Download report"),
    ],
)
def test_every_word_asked_for_must_be_there(said, name):
    m = match_ax(said, PAGE)
    assert (m and m[0]["title"]) == name


def test_names_that_hold_an_ordinal_or_are_written_apart():
    form = [el("field", n, 10, 100 * i, 300) for i, n in enumerate(["Last name", "Middle name", "First name"], 1)]
    assert match_ax("first name field", form)[0]["title"] == "First name"
    assert match_ax("last name", form)[0]["title"] == "Last name"
    assert match_ax("second field", form)[0]["title"] == "Middle name"
    bar = [el("button", "Login", 10, 10), el("button", "New message", 10, 50), el("button", "New tab", 10, 90)]
    assert match_ax("log in button", bar)[0]["title"] == "Login"
    assert match_ax("new tab button", bar)[0]["title"] == "New tab"
    assert match_ax("new tab button", bar[:2]) is None


class Chooser:
    def __init__(self, pick: str, p: float = 0.9):
        self.pick, self.p, self.asked = pick, p, []

    async def decide(self, questions, images=None):
        q = questions[0]
        self.asked.append(q.options)
        choice = next((o for o in q.options if self.pick in o), "none of these")
        return [Answer(name=q.name, kind="choice", choice=choice, probabilities={choice: self.p})]


class Grounder:
    name = "fake"

    def __init__(self, pt):
        self.pt, self.calls = pt, 0

    async def locate(self, target, frame):
        self.calls += 1
        return self.pt


def find(target, cands, chooser=None, grounder=None):
    async def ax():
        return cands

    r = Resolver(ax, grounder, lambda: FRAME, chooser=chooser)
    return asyncio.run(r.find(target, wait_s=0)), r


SAVES = [el("button", "Save draft", 100, 200), el("button", "Save template", 100, 300, 60)]


def test_a_close_call_is_asked_not_guessed():
    chooser = Chooser("Save draft")
    f, _ = find("save button", SAVES, chooser)
    assert (f.x, f.y) == (140, 215) and f.via == "ax+choice"
    assert len(chooser.asked[0]) == 3  # the two close ones and "none of these"
    # Not sure, or nobody to ask: say which ones it could be, never a pixel guess.
    grounder = Grounder((1, 1))
    for chooser in (Chooser("Save draft", 0.45), Chooser("nothing"), None):
        f, r = find("save button", SAVES, chooser, grounder)
        why = r.why_missed("save button")
        assert f is None and "Save draft" in why and "Save template" in why and r.kind == "close"
        assert [o.label for o, _ in r.options] == ["button 'Save draft'", "button 'Save template'"]
    assert grounder.calls == 0
    # An exact name is no close call.
    f, _ = find("save", [*SAVES, el("button", "Save", 100, 400)])
    assert f.via == "ax" and f.y == 415


def test_the_same_name_twice_asks_and_nested_names_do_not():
    twice = [el("button", "Download", 900, y) for y in (300, 340, 380)]
    f, r = find("download button", twice, Chooser("Download"))
    assert f is None and "3 controls" in r.why_missed("download button")
    f, _ = find("second download button", twice)
    assert f.y == 355
    nested = [el("link", "Pricing", 100, 100, 200, 40), el("link", "Pricing", 120, 105, 90, 30)]
    assert find("pricing", nested)[0].via == "ax"


def test_a_risky_name_nobody_said_is_not_clicked_on_a_partial_match():
    assert best_match("account button", PAGE).unasked_risk("account button")
    f, r = find("account button", PAGE)
    assert f is None and "Delete account" in r.why_missed("account button")
    assert find("delete account", PAGE)[0].via == "ax"


def test_like_takes_the_post_on_screen_and_never_a_neighbour():
    def feed(first, second, y=800):
        return [el("document", "X", 0, 0, 1900, 1000), el("button", first, 700, 100), el("button", second, 700, y)]

    assert find("like button", feed("Like", "3 Likes. Like"))[0].y == 815
    # That post is liked already: another post's Like is not what was meant.
    f, r = find("like button", feed("Like", "3 Likes. Liked"), Chooser("Like"), Grounder((740, 115)))
    assert f is None and "already liked" in r.why_missed("like button")
    assert find("first like button", feed("Like", "3 Likes. Liked"))[0].y == 115


def test_a_point_from_the_screenshot_goes_to_the_control_it_is_on():
    size = (1900, 1000)
    assert snap((715, 408), PAGE, size)["title"] == "Open"
    assert snap((797, 415), PAGE, size)["title"] == "Open"  # 7 px beside it
    assert snap((1500, 500), PAGE, size) is None  # the page itself is no target
    f, _ = find("blue thing in the middle", PAGE, None, Grounder((705, 404)))
    assert (f.x, f.y) == (745, 415) and f.via == "grounder:fake" and f.element["title"] == "Open"
    f, r = find("the bin", PAGE, None, Grounder((310, 610)))
    assert f is None and "Delete account" in r.why_missed("the bin")
    f, _ = find("the canvas dot", PAGE, None, Grounder((1500, 500)))
    assert (f.x, f.y) == (1500, 500) and f.element is None


def with_agent(cands, body):
    async def run():
        s = _session()
        shown = {"now": cands}

        async def ax_query():
            return shown["now"]

        s.ax_query = ax_query
        await s.live_start()
        try:
            return await body(s.live, shown)
        finally:
            await s.live_stop()

    return asyncio.run(run())


def moved(cands, dy):
    return [dict(c, y=c["y"] + dy) for c in cands]


def test_a_ref_follows_its_control_after_a_scroll():
    page = [el("button", "Reply", 100, 300), el("button", "Archive", 100, 500)]

    async def body(a, shown):
        ref = (await a.tool_find("archive button"))["ref"]
        shown["now"] = moved(page, -200)  # Archive is where Reply was
        line, err = await a._resolve_line(f"click @{ref}")
        assert err is None and line == "click 140 315"
        shown["now"] = page[:1]
        line, err = await a._resolve_line(f"click @{ref}")
        assert line is None and "no longer" in err

    with_agent(page, body)


def test_a_ref_to_one_of_several_is_dropped_once_the_page_scrolled():
    rows = [el("button", "Download", 900, y) for y in (300, 340, 380)]

    async def body(a, shown):
        ref = (await a.tool_find("second download button"))["ref"]
        line, err = await a._resolve_line(f"click @{ref}")
        assert err is None and line == "click 940 355"
        shown["now"] = moved(rows, -40)  # the third is exactly where the second was
        a._moved_t = a.s.clock.now() + 1
        line, err = await a._resolve_line(f"click @{ref}")
        assert line is None and fail_kind(err) == "unclear"

    with_agent(rows, body)


def test_the_model_is_told_why_and_the_log_only_the_kind():
    async def body(a, shown):
        out = await a.tool_act(['click @"save button"'])
        assert not out["ok"] and "Save draft" in out["error"]
        assert fail_kind(out["error"]) == "unclear"
        assert "Save template" in (await a.tool_find("save button"))["why"]

    with_agent(SAVES, body)


def test_a_web_like_takes_the_post_that_fills_the_page():
    def page(split):
        rows = [dict(n=1, role="document", title="Home / X", x=0, y=10, w=128, h=86)]
        for y, h in ((10, split), (10 + split, 86 - split)):
            parts = [("article", "", 0, h), ("text", f"Post at {y}", 1, 5), ("button", "Like", h - 8, 6)]
            for role, title, dy, hh in parts:
                rows.append(dict(n=len(rows) + 1, role=role, title=title, x=10, y=y + dy, w=100, h=hh))
        return web.Page(dict(table="t", frame=[128, 96], elements=rows), Frame(b"", 128, 96, 0, seq=1))

    for text in ("click the like button", "like this post"):
        assert page(20).select(web.request(text)).point[1] > 80
        assert page(65).select(web.request(text)).point[1] < 75
        with pytest.raises(web.InstantError):
            page(43).select(web.request(text))


def test_a_control_that_moved_while_a_model_was_thinking_is_clicked_where_it_is():
    shown = {"now": SAVES}

    class Slow(Chooser):
        async def decide(self, questions, images=None):
            shown["now"] = moved(SAVES, 50)
            return await super().decide(questions, images)

    async def ax():
        return shown["now"]

    r = Resolver(ax, None, lambda: FRAME, chooser=Slow("Save draft"))
    assert asyncio.run(r.find("save button", wait_s=0)).y == 265

    class SlowGrounder(Grounder):
        async def locate(self, target, frame):
            shown["now"] = SAVES[:1]
            return 130, 315  # where Save template was

    r = Resolver(ax, SlowGrounder(None), lambda: FRAME)
    f = asyncio.run(r.find("the purple one", wait_s=0))
    assert f.element is None and (f.x, f.y) == (130, 315)  # bare pixels: the safety check gets no name


def test_a_ref_to_one_of_several_is_dropped_when_a_row_went():
    rows = [el("button", "Remove", 900, y) for y in (300, 340, 380)]

    async def body(a, shown):
        ref = (await a.tool_find("second remove button"))["ref"]
        a.last_act_t = a.s.clock.now() + 1  # a click, which leaves same rows alone
        assert (await a._resolve_line(f"click @{ref}"))[0] == "click 940 355"
        shown["now"] = rows[:2]  # one removed: the third row is now the second
        line, err = await a._resolve_line(f"click @{ref}")
        assert line is None and "Ask which one" in err

    with_agent(rows, body)
