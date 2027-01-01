"""A click on a button or link that is further down the page: the page scrolls
to it, Glider looks again and clicks it there. Fakes only."""

from __future__ import annotations

import pytest
from test_live_clicks import NEWS, Grounder, el, resolver
from test_live_grid import ear
from test_live_numbers import live, says

from glider.live import resolve
from glider.live.agent import EAR_DID
from glider.live.resolve import page_name, same_name

TERMS = el("link", "Terms & Conditions", 100, 400)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name, s in (("REACH_LOOK_S", 0.01), ("REACH_S", 0.2), ("REACH_FRAME_S", 0.0), ("GROUND_WITH_OPTIONS_S", 0.01)):
        monkeypatch.setattr(resolve, name, s)


def page(s, *below, moves=0, shows=True):
    """A page with these controls out of view; scrolled to, one glides in
    for `moves` more looks."""
    s.platform, s.mode, s.local = "windows", "drive", False
    s.capabilities = {"ax.query", "ax.reveal_control"}
    s.asked, s.left = [], 0

    async def reveal(name):
        s.asked.append(name)
        fits = [c for c in below if same_name(c, name)]
        if any(same_name(c, name) for c in s.rows):
            return 0
        if len(fits) == 1 and shows:
            s.rows.append(dict(fits[0], y=fits[0]["y"] + 40 * moves))
            s.left = moves
        return len(fits)

    r = s.live.resolver

    async def look(*_):
        rows = [dict(c) for c in s.rows]
        if s.left:
            s.left -= 1
            s.rows[-1]["y"] -= 40
        return rows

    s.reveal_control, r.ax_query, r.control_query = reveal, look, None


def test_what_a_control_is_called_on_the_page():
    for said, name in (
        ("the Subscribe button", "Subscribe"), ('"Sign up for free" link', 'Sign up for free'), ("Terms and conditions", "Terms and conditions"),
        ("a button", "button"), ("button", "button"), ("Email field", "Email"), ("", ""),
    ):  # fmt: skip
        assert page_name(said) == name
    assert same_name(el("link", "Sign-up: for free!", 0, 0), "sign up for free")
    assert not same_name(el("link", "Subscribed", 0, 0), "subscribe") and not same_name(el("link", "", 0, 0), "")


@pytest.mark.parametrize("line", ['click @"Terms & Conditions link"', 'rightclick @"terms conditions"'])
def test_a_named_control_out_of_view_is_scrolled_to_and_clicked_once_it_stands_still(line):
    async def check(s, agent):
        page(s, TERMS, moves=3)
        says(agent, "click terms and conditions")
        out = await agent.tool_act([line])
        assert out["ok"], out
        assert len(s.asked) == 1 and s.ran == [f"{line.split()[0]} 110 422"], "where it stopped, not where it passed"
        assert agent._moved_t is not None

    live(check)


def test_two_of_that_name_are_asked_about_and_the_page_stays():
    async def check(s, agent):
        page(s, TERMS, dict(TERMS, y=700))
        out = await agent.tool_act(['click @"Terms & Conditions"'])
        assert (
            not out["ok"] and s.ran == [] and "2 controls further along" in out["error"] and "Ask which" in out["error"]
        )

    live(check)


@pytest.mark.parametrize(
    "below, shows, why", [(TERMS, False, "did not come into view"), (dict(TERMS, enabled=False), True, "disabled")]
)
def test_one_that_cannot_be_clicked_is_said(below, shows, why):
    async def check(s, agent):
        page(s, below, shows=shows)
        out = await agent.tool_act(['click @"Terms & Conditions"'])
        assert not out["ok"] and s.ran == [] and why in out["error"]

    live(check)


def test_the_page_moves_for_a_click_only_and_only_when_nothing_in_view_fits():
    async def check(s, agent):
        page(s, TERMS, el("button", "Subscribe", 100, 500))
        assert (await agent.tool_find("Terms & Conditions"))["found"] is False
        await agent.tool_draw(['circle @"Terms & Conditions" 30'])
        await agent.tool_act(['move @"Terms & Conditions"'])
        assert s.asked == []
        assert (await agent.tool_act(['click @"Subscribe now"']))["ok"]
        assert s.asked == [] and s.ran == ["click 1060 135"]
        # Nothing of that name anywhere: as before.
        assert not (await agent.tool_act(['click @"Zebra crossing"']))["ok"] and s.asked == ["Zebra crossing"]

    live(check)


@pytest.mark.parametrize("case", ["old client", "dry run", "screen held"])
def test_the_page_never_moves_where_glider_may_not_act(case):
    async def check(s, agent):
        page(s, TERMS)
        if case == "old client":
            s.capabilities = {"ax.query", "ax.reveal"}
        if case == "dry run":
            s.mode = "dry-run"
        if case == "screen held":
            s.frame_hold = lambda *_: "a password field shows"
        await agent.tool_act(['click @"Terms & Conditions"'])
        assert s.asked == [] and s.ran == []

    live(check)


def bind(s):
    """The client can bind a press to what shows now."""
    s.live.resolver.control_query = lambda req: resolver(s.rows, Grounder()).control_query(req)


def test_heard_on_this_computer_it_needs_no_model():
    async def check(s, agent):
        page(s, el("button", "Join", 100, 500), moves=1)
        bind(s)
        await ear(agent, s)("Click the Join button.")
        assert s.asked == ["join"] and len(s.ran) == 1 and s.ran[0].startswith("press #")
        assert (await agent.tool_act(['click @"Join"']))["note"] == EAR_DID and len(s.ran) == 1

    live(check)


def test_new_words_while_the_page_moves_stop_the_click():
    async def check(s, agent):
        page(s, el("button", "Join", 100, 500), moves=1)
        bind(s)
        reveal = s.reveal_control

        async def meanwhile(name):
            agent.ear.started_t += 1
            return await reveal(name)

        s.reveal_control = meanwhile
        await ear(agent, s)("Click the Join button.")
        assert s.asked == ["join"] and s.ran == []

    live(check)


@pytest.mark.parametrize("said", ["Click the Subscribe button.", "Click the Delete button.", "Click the Reply button."])
def test_heard_here_anything_unsure_is_left_to_the_model(said):
    async def check(s, agent):
        reply = el("button", "Reply", 100, 500)
        # "Subscribe now" is in view; Delete is never pressed from here; two can be "Reply".
        page(s, el("button", "Subscribe", 100, 600), el("button", "Delete", 100, 700), reply, dict(reply, y=900))
        bind(s)
        await ear(agent, s)(said)
        assert s.ran == [] and agent._ear_did is None and len(s.rows) == len(NEWS)

    live(check)


def test_the_client_is_asked_by_name_only():
    async def check(s, agent):
        sent = []

        async def request(key, event, timeout, **data):
            sent.append((event, {k: v for k, v in data.items() if k != "query_id"}))
            return {"revealed": 1}

        s.request = request
        assert await s.reveal_control("Subscribe") == 1
        assert sent == [("ax.query", {"reveal_control": "Subscribe"})]

        async def none(*_, **__):
            return None

        s.request = none
        assert await s.reveal_control("Subscribe") is None

    live(check)
