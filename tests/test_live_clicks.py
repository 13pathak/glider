"""Clicks that land on what was asked for, and text selected as a hand does."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from brain_host import as_brain_host
from test_live_agent_refs import _jpeg, _session

from glider import web_targets as web
from glider.capture.ring import FrameRing
from glider.commands import parse_line
from glider.live.agent import GIVE_UP
from glider.live.resolve import Resolver, click_point, where
from glider.safety.gate import SafetyGate
from glider.types import Frame


def el(role, title, x, y, w=100, h=30, **kw):
    return dict(role=role, title=title, x=x, y=y, w=w, h=h, **kw)


BAR = el("field", "Address and search bar", 200, 50, 600, value="https://news.example.test")
NEWS = [
    el("document", "News", 0, 100, 1280, 700),
    BAR,
    el("link", "Budget 2027: what changes for small firms", 100, 203, 500, 24),
    el("link", "Rain warning for the coast this weekend", 100, 303, 500, 24),
    el("text", "Weekend letters", 100, 350, 300),
    el("button", "Subscribe now", 1000, 120, 120),
]
FILES = [
    el("document", "Files", 0, 100, 1280, 700),
    BAR,
    *(
        e
        for i, n in enumerate(("Invoice 23", "Invoice 24", "Invoice 25"))
        for e in (el("text", n, 100, 200 + i * 60, 200), el("button", "Download", 800, 200 + i * 60))
    ),
]


class Grounder:
    name = "shot"

    def __init__(self, pt=None):
        self.pt, self.asked = pt, []

    async def locate(self, target, frame):
        self.asked.append(target)
        return self.pt


def resolver(rows, grounder=None, chooser=None):
    ring = FrameRing()
    ring.push(Frame(_jpeg(), 1280, 831, 0.0, changed=True))

    async def ax(*_):
        return [dict(e) for e in rows]

    async def control(request):
        reply = dict(table="a", frame=[1280, 831], elements=[dict(e, n=i + 1) for i, e in enumerate(rows)])
        return web.Page(reply, ring.newest()).select(request)

    return Resolver(ax, grounder, ring.newest, ring=ring, control_query=control, chooser=chooser)


@pytest.mark.parametrize(
    "said, y",
    [
        ("click on subscribe", 135),
        ("click on the subscribe button", 135),
        ("budget 2027 link", 215),
        ("click on budget 2027", 215),
        ("click on the budget 2027 story", 215),
        ("click on the rain warning article", 315),
        ("click Subscribe now", 135),
    ],
)
def test_a_name_that_is_not_the_exact_label_still_finds_its_control(said, y):
    """22 Dec 2026: 17 of 23 clicks failed at once, because the strict lookup
    of web buttons wants the whole label and nothing was tried after it."""
    g = Grounder((5, 5))
    f = asyncio.run(resolver(NEWS, g).find(said, wait_s=0))
    assert f is not None and f.y == y and f.via == "ax" and not g.asked


def test_like_and_unknown_posts_stay_strict():
    g, chooser = Grounder((5, 5)), AsyncMock()
    r = resolver([*NEWS, el("button", "3 Likes. Like", 100, 400), el("button", "9 Likes. Like", 100, 600)], g, chooser)
    for said in ("like the post by @bob", "like the fifth post", "click the like button on x.com"):
        assert asyncio.run(r.find(said, wait_s=0)) is None and r.kind == "like" and not r.options
        assert [f.label for f, _ in r.likes] == ["button '3 Likes. Like'", "button '9 Likes. Like'"]
    assert not g.asked and not chooser.decide.called


def test_the_same_button_in_every_row_is_offered_with_its_row():
    chooser = AsyncMock()
    r = resolver(FILES, Grounder((850, 215)), chooser)  # the screenshot points at the first one
    for said in ("click Download", "download button for my invoice"):
        assert asyncio.run(r.find(said, wait_s=0)) is None
        assert r.kind == "twins" and [w for _, w in r.options] == ["Invoice 23", "Invoice 24", "Invoice 25"]
    assert not chooser.decide.called  # it reads names only: they are all "Download"
    # With its row said as it is written, there is nothing to offer.
    f = asyncio.run(r.find("click Download for Invoice 24", wait_s=0))
    assert (f.x, f.y) == (850, 275)


def test_a_paragraph_that_mentions_the_words_is_not_clicked_for_them():
    rows = [*NEWS[:2], el("text", "You can subscribe to our letters at any time of the year", 100, 200, 600)]
    g = Grounder((1100, 135))
    f = asyncio.run(resolver(rows, g).find("subscribe button", wait_s=0))
    assert g.asked and (f.x, f.y) == (1100, 135)  # the picture of it, not the paragraph


def test_a_miss_lists_what_is_close():
    r = resolver(NEWS, Grounder())
    assert asyncio.run(r.find("weather warning", wait_s=0)) is None
    assert [f.label for f, _ in r.options] == ["link 'Rain warning for the coast this weekend'"]
    assert asyncio.run(r.find("purple elephant", wait_s=0)) is None and not r.options


def test_links_with_the_same_words_are_offered_and_numbers_are_part_of_a_name():
    rows = [NEWS[0], BAR]
    for i, (story, count, ago) in enumerate(
        [("First story", 163, 4), ("Second story", 17, 2), ("Third story", 6, 4), ("Fourth story", 38, 1)]
    ):
        y = 150 + i * i * 60  # uneven: one gap is most of the page
        rows += [el("link", story, 100, y, 300), el("link", f"{ago} hours ago", 100, y + 20, 80, 14)]
        rows += [el("link", f"{count} comments", 200, y + 20, 80, 14)]
    r = resolver(rows)
    f = asyncio.run(r.find("click 17 comments", wait_s=0))  # not the 17th "comments"
    assert (f.x, f.y) == (240, 237)
    assert asyncio.run(r.find("click 4 hours ago", wait_s=0)) is None and r.kind == "twins"
    assert [w for _, w in r.options] == ["163 comments", "6 comments"] or len(r.options) == 2
    f = asyncio.run(r.find("click the 2nd comments link", wait_s=0))
    assert f is not None and f.y == 237


def test_a_link_over_two_lines_is_clicked_on_its_own_words():
    # "... in [civil law / jurisdictions] known also as": the box spans both
    # lines, and its middle is the text between the two parts.
    assert click_point(el("link", "civil law jurisdictions", 264, 398, 444, 46)) == (274, 434)
    assert click_point(el("link", "Mortgage law", 680, 212, 95, 20)) == (727, 222)  # one line
    assert click_point(el("button", "A tall button", 100, 100, 200, 60)) == (200, 130)
    assert click_point(el("link", "Logo", 10, 10, 120, 50)) == (70, 35)


def test_where_names_the_row_then_what_is_above():
    assert where(FILES[3], FILES) == "Invoice 23"
    assert where(NEWS[3], NEWS) == "Budget 2027: what changes for small firms"
    assert where(el("button", "Alone", 5, 5), []) == ""


def live(check, rows=None, **attrs):
    async def run():
        s = _session()
        s.ran = []

        async def act(lines, *, control=None, text_drag=None):
            s.ran.append((lines[-1], text_drag))
            return [f"{lines[-1]} (ok)"]

        s.live_act = act
        for k, v in attrs.items():
            setattr(s, k, v)
        await s.live_start()
        try:
            if rows is not None:
                r = resolver(rows, Grounder())
                s.live.resolver = r
            await check(s, s.live)
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_live_picks_one_of_the_listed_controls_by_its_ref():
    async def check(s, agent):
        agent.user_text = "click the download for my second invoice from the top"
        out = await agent.tool_act(['click @"Download"'])
        assert not out["ok"] and not s.ran
        assert "button 'Download' (Invoice 24)" in out["error"] and "ask which one" in out["error"]
        ref = out["error"].split(" button 'Download' (Invoice 24)")[0].split("@")[-1]
        out = await agent.tool_act([f"click @{ref}"])
        assert out["ok"] and s.ran == [("click 850 275", None)]

    live(check, FILES)


def test_a_ref_that_was_not_listed_does_not_stand_for_a_named_row():
    async def check(s, agent):
        await agent.tool_act(['click @"Download"'])
        old = next(iter(agent._offered))
        agent._offered = set()  # the user spoke again
        agent.user_text = "click Download for Invoice 25"
        out = await agent.tool_act([f"click @{old}"])
        assert not out["ok"] and "doesn't match" in out["error"] and not s.ran

    live(check, FILES)


def test_a_row_that_is_not_there_never_gets_another_rows_button():
    async def check(s, agent):
        agent.user_text = "click Download for Invoice 99"
        out = await agent.tool_act(['click @"Download button"'])
        assert not out["ok"] and not s.ran and "(Invoice 24)" in out["error"]

    live(check, FILES)

    async def only_one(s, agent):
        agent.user_text = "click Download for Invoice 99"
        out = await agent.tool_act(['click @"Download button"'])
        assert not out["ok"] and not s.ran and "@t1 button 'Download'" in out["error"]

    live(only_one, FILES[:4])

    async def named(s, agent):
        agent.user_text = "click on the story on the rain"
        out = await agent.tool_act(['click @"Rain warning for the coast"'])
        assert out["ok"] and s.ran == [("click 350 315", None)]

    live(named, NEWS)


def test_a_plain_name_is_looked_up_as_the_model_wrote_it():
    async def check(s, agent):
        agent.user_text = "click on the subs crab"  # what the transcript made of it
        out = await agent.tool_act(['click @"Subscribe now"'])
        assert out["ok"], out

    live(check, NEWS)


def test_the_model_is_told_to_stop_after_three_misses():
    async def check(s, agent):
        for n in range(3):
            out = await agent.tool_act([f'click @"purple elephant {n}"'])
            assert (GIVE_UP.rstrip(".") in out["error"]) == (n == 2)

    live(check, NEWS)


# ------------------------------------------------------------------ select

SPOT = [[310, 426, 859, 32], [296, 470, 67, 32]]


def text_page(answers):
    """`text_spots` that gives `answers` in turn (the last one again)."""
    asked = []

    async def text_spots(text, *, deselect=False):
        asked.append((text, deselect))
        return answers[min(len(asked), len(answers)) - 1]

    return text_spots, asked


def selecting(answers, check):
    spots, asked = text_page(answers)
    live(check, NEWS, text_spots=spots, selects_text=lambda: True)
    return asked


def test_select_drags_from_the_first_letter_to_the_last_and_checks_it():
    async def check(s, agent):
        out = await agent.tool_act(['select "variable-rate mortgages"'])
        assert out == {"ok": True, "done": ['select "variable-rate mortgages" (ok)']}
        assert s.ran == [("drag 311 442 362 486", (311, 442, 362, 486))]

    asked = selecting([([SPOT], False), ([SPOT], True)], check)
    # The old selection goes first: a drag on it would move it. Then only a look.
    assert asked == [("variable-rate mortgages", True), ("variable-rate mortgages", False)]


def test_words_that_begin_on_a_link_are_dragged_over_from_their_end():
    async def check(s, agent):
        agent.resolver = resolver([*NEWS[:2], el("link", "Budget 2027", 110, 200, 90)])
        out = await agent.tool_act(['select "Budget 2027"'])
        assert out["ok"] and s.ran == [("drag 201 215 111 215", (201, 215, 111, 215))]

    selecting([([[[110, 200, 90, 30]]], False), ([[[110, 200, 90, 30]]], True)], check)


@pytest.mark.parametrize(
    "spot, why",
    [
        ([1010, 125, 60, 20], "a button's own label: down and up on it is a click"),
        ([200, 205, 80, 20], "the middle of a link: both ways start on it"),
        ([900, 125, 110, 20], "ends on a button"),
    ],
)
def test_words_on_a_button_are_never_dragged_over(spot, why):
    async def check(s, agent):
        out = await agent.tool_act(['select "Subscribe now"'])
        assert out["ok"] and "Find" in out["done"][0]
        assert not any(line.startswith("drag") for line, _ in s.ran), why

    selecting([([[spot]], False), ([[spot]], True)], check)


def test_nothing_is_dragged_when_the_controls_are_unknown():
    async def check(s, agent):
        agent.resolver.ax_query = AsyncMock(return_value=None)
        agent.resolver.ax_search = None
        await agent.tool_act(['select "rates"'])
        assert not any(line.startswith("drag") for line, _ in s.ran)

    selecting([([SPOT], False)], check)


def test_the_session_lets_only_that_drag_through_smooth(monkeypatch):
    """The real path: Session.live_act builds the brain and its gate."""
    as_brain_host(monkeypatch, "windows")
    seen = []

    async def run():
        s = _session()
        s.platform, s.safety_check = "windows", "smooth"
        brain = s.brain

        def watched():
            b = brain()
            assess = b.gate.assess

            async def spy(cmd, *a, **k):
                v = await assess(cmd, *a, **k)
                seen.append((cmd.raw, v.backend))
                return v

            b.gate.assess = spy
            return b

        monkeypatch.setattr(s, "brain", watched)
        spot = (311, 442, 362, 486)
        await s.live_act(["drag 311 442 362 486"], text_drag=spot)
        await s.live_act(["drag 311 442 362 487"], text_drag=spot)
        await s.live_act(["drag 311 442 362 486"])  # the next line borrows nothing

    asyncio.run(run())
    assert [b == "smooth" for _, b in seen] == [True, False, False], seen


def test_a_wrong_selection_is_dropped_and_dragged_again_from_the_other_end():
    """A pop-up left by the last selection covered the words (seen on a real
    page, 22 Dec 2026): the first drag ended on it."""

    async def check(s, agent):
        assert (await agent.tool_act(['select "rates"']))["ok"]
        assert [line for line, _ in s.ran] == ["drag 311 442 362 486", "drag 364 486 311 442"]
        assert all(line == "drag " + " ".join(map(str, d)) for line, d in s.ran)

    wrong = ([SPOT], False)
    asked = selecting([wrong, wrong, wrong, wrong, wrong, ([SPOT], True)], check)
    assert [d for _, d in asked] == [True, False, False, False, True, False]


def test_select_says_when_something_else_was_selected():
    async def check(s, agent):
        out = await agent.tool_act(['select "rates"', "press ctrl+c"])
        assert not out["ok"] and "selected something else" in out["error"]
        assert "press ctrl+c" not in [line for line, _ in s.ran]  # it would copy the wrong words

    selecting([([SPOT], False)], check)


def test_words_that_show_twice_are_asked_about_and_can_be_numbered():
    two = [[[100, 100, 50, 20]], [[100, 500, 50, 20]]]

    async def check(s, agent):
        out = await agent.tool_act(['select "rates"'])
        assert not out["ok"] and "show 2 times" in out["error"] and not s.ran
        out = await agent.tool_act(['select "rates" 3'])
        assert not out["ok"] and "only 2 times" in out["error"] and not s.ran
        assert (await agent.tool_act(['select "rates" 2']))["ok"]
        assert s.ran[-1][0] == "drag 101 510 149 510"

    selecting([(two, False), (two, False), (two, False), (two, True)], check)


def test_words_further_down_are_scrolled_to_then_dragged_over():
    async def check(s, agent):
        out = await agent.tool_act(['select "hidden phrase"'])
        assert out["ok"], out
        lines = [line for line, _ in s.ran]
        assert lines[0].endswith("+f") and 'type "hidden phrase"' in lines and lines[-1].startswith("drag ")

    asked = selecting([([], False), ([SPOT], True), ([SPOT], False), ([SPOT], True)], check)
    assert [d for _, d in asked] == [True, False, True, False]


def test_what_find_selected_is_kept_when_the_words_cannot_be_placed():
    """22 Dec 2026, 4 of 4: Find had selected the words, then asking where
    they were dropped the selection and the select failed."""

    async def check(s, agent):
        out = await agent.tool_act(['select "variable-rate mortgages"'])
        assert out["ok"] and "Find" in out["done"][0]
        assert not any(line.startswith("drag") for line, _ in s.ran)

    asked = selecting([([], False), ([], True)], check)
    assert [d for _, d in asked] == [True, False]


def test_words_not_on_the_page_are_not_selected():
    async def check(s, agent):
        out = await agent.tool_act(['select "not here"'])
        assert not out["ok"] and "not on the page" in out["error"]
        assert not any(line.startswith("drag") for line, _ in s.ran)

    selecting([([], False)], check)


def test_only_the_drag_over_found_words_skips_the_model_in_smooth(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    asked = []

    class Decider:
        name = "model"

        async def decide(self, *a, **k):
            asked.append(1)
            raise TimeoutError

    async def run(line, smooth=True, held=()):
        asked.clear()
        gate = SafetyGate(Decider(), platform="windows")
        gate.smooth, gate.text_drag = smooth, (311, 442, 362, 486)
        await gate.assess(parse_line(line, width=1280, height=800), held=held)
        return bool(asked)

    assert not asyncio.run(run("drag 311 442 362 486"))
    assert asyncio.run(run("drag 311 442 362 487"))  # any other drag is still checked
    assert asyncio.run(run("drag 311 442 362 486", held=("shift",)))
    assert asyncio.run(run("drag 311 442 362 486", smooth=False))
