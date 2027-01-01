"""Tabs by voice, done on the computer; one click for one request; lines that
cannot run fail before anything is looked up. From the log of 25 Dec 2026."""

from __future__ import annotations

import asyncio

import pytest
from test_live_clicks import NEWS, el
from test_live_grid import ear
from test_live_numbers import live, says

from glider.live import numbers, scroll, tabs
from glider.live.agent import CLICKED_ONCE, EAR_DID
from glider.live.numbers import Command
from glider.live.scroll import Ask


@pytest.mark.parametrize(
    "said, keys",
    [
        ("New tab.", "ctrl+t"), ("open a new tab please", "ctrl+t"), ("Close this tab.", "ctrl+w"),
        ("close the current tab", "ctrl+w"), ("Next tab", "ctrl+tab"), ("go to the previous tab", "ctrl+shift+tab"),
        ("Reopen the last closed tab", "ctrl+shift+t"), ("tab three", "ctrl+3"), ("switch to tab number 2", "ctrl+2"),
        ("Open the tab in the left.", "ctrl+shift+tab"), ("Move to tab in the left", "ctrl+shift+tab"),
        ("open the tab next to left", "ctrl+shift+tab"), ("go to the tab on the right side", "ctrl+tab"),
    ],
)  # fmt: skip
def test_tabs_are_understood(said, keys):
    assert tabs.command(said).keys == keys


def test_other_words_close_no_tab():
    for said in ("close the tab with the video", "close all tabs", "close the other tabs", "don't close this tab",
                 "close", "close it", "close this", "close the window", "next", "new tab and go to x.com", "tab", "tab 12",
                 "close the tab on the right", "the tab on the left", "open the tab on the left of the video"):  # fmt: skip
        assert tabs.command(said) is None, said


NOTEPAD = [el("field", "Text editor", 0, 100, 1280, 700), el("button", "Settings", 1200, 60, 40)]


def test_a_tab_is_closed_once_whoever_hears_it_first():
    async def check(s, agent):
        s.platform = "windows"
        hears = ear(agent, s)
        await hears("Close this tab.")
        assert s.ran == ["press ctrl+w"]
        assert (await agent.tool_act(["press ctrl+w"]))["note"] == EAR_DID and len(s.ran) == 1
        # The model was quicker. Windows' clock moves 15 ms at a time.
        await asyncio.sleep(0.05)
        began = agent.ear.started_t = s.clock.now()
        agent.ear.starts += 1
        await asyncio.sleep(0.02)
        says(agent, "close this tab")
        assert (await agent.tool_act(["press ctrl+w"]))["ok"] and len(s.ran) == 2
        await agent._heard_here("Close this tab.", began)
        assert len(s.ran) == 2

    live(check)


def test_only_a_browser_has_tabs():
    async def check(s, agent):
        s.platform = "windows"
        await ear(agent, s)("Close this tab.")
        assert s.ran == [] and agent._ear_did is None, "the model may know better"

    live(check, NOTEPAD)


@pytest.mark.parametrize(
    "said, chord",
    [
        ("Open the find bar.", "ctrl+f"),
        ("Go back", "alt+left"),
        ("Go forward", "alt+right"),
        ("Refresh the page", "ctrl+r"),
        ("Buscar en esta página", "ctrl+f"),
    ],
)
def test_short_browser_commands_do_not_wait_for_the_model(said, chord):
    async def check(s, agent):
        s.platform = "windows"
        await ear(agent, s)(said)
        assert s.ran == [f"press {chord}"]
        assert (await agent.tool_act(s.ran.copy()))["note"] == EAR_DID
        assert len(s.ran) == 1

    live(check)


def test_a_web_form_or_a_value_mentioning_address_is_not_a_browser_toolbar():
    async def check(s, agent):
        s.platform = "windows"
        hears = ear(agent, s)
        for field in (
            el("field", "Address", 30, 200),
            el("field", "Notes", 30, 30, value="address"),
            el("field", "Email address", 30, 30),
        ):
            s.rows[1] = field
            await hears("Open the find bar")
            await hears("Close this tab")
        assert s.ran == [] and agent._ear_did is None

    live(check)


def test_a_known_nonbrowser_with_embedded_web_content_is_not_a_browser():
    async def check(s, agent):
        s.platform = "windows"
        s.target_app = "Mail"
        await ear(agent, s)("Reload")
        assert not s.ran

    live(check)


def test_no_local_shortcut_for_other_words():
    for text in ('"find"', "find my keys", "go back to my inbox", "forward", "refresh then go back", "undo"):
        assert tabs.command(text) is None


def test_exact_web_click_uses_one_native_control_and_declines_a_model_retry():
    async def check(s, agent):
        s.platform = "windows"
        act = s.live_act
        controls = []

        async def record(lines, *, control=None):
            controls.append(control)
            return await act(lines, control=control)

        s.live_act = record
        await ear(agent, s)("Click the Search button.")
        assert s.ran == ["press #7"] and controls[0].table.elements[7]["title"] == "Search"
        assert (await agent.tool_act(['click @"Search"']))["note"] == EAR_DID
        assert (await agent.tool_task("delegate", "Click the Search button"))["note"] == EAR_DID
        assert len(s.ran) == 1

    live(check, [*NEWS, el("button", "Search", 200, 500)])


def test_denied_native_click_is_not_retried():
    async def check(s, agent):
        s.platform = "windows"

        async def denied(lines, *, control):
            s.ran.extend(lines)
            return ["denied: user declined"]

        s.live_act = denied
        await ear(agent, s)("Click the Search button")
        assert (await agent.tool_act(['click @"Search"']))["note"] == EAR_DID
        assert s.ran == ["press #7"] and s.told

    live(check, [*NEWS, el("button", "Search", 200, 500)])


def test_ambiguous_partial_risky_or_qualified_clicks_stay_with_the_model():
    async def check(s, agent):
        s.platform = "windows"
        hears = ear(agent, s)
        for text in (
            "Click the Search button",
            "Click the Subscribe button",
            "Click the Delete button",
            "Click the Send button",
            "Click the Go button",
            "Click the Okay button",
            "Don't click the Next button",
            "Click the Next button on the last row",
            "Click Next button and then go back",
            "Click the Next link",
        ):
            await hears(text)
        agent.resolver.control_query = None
        await hears("Click the Next button")
        assert s.ran == [] and agent._ear_did is None

    rows = [
        *NEWS,
        *(
            el("button", name, 150, 200 + n * 40)
            for n, name in enumerate(("Search", "Search", "Next", "Delete", "Send"))
        ),
        el("button", "Go", 150, 550, enabled=False),
        el("button", "Okay", 150, 600, dialog="Delete all?"),
    ]
    live(check, rows, mode="never_ask")


def test_a_control_lookup_cannot_click_after_a_new_utterance_or_a_model_action():
    async def check(s, agent):
        s.platform = "windows"
        hears = ear(agent, s)
        lookup = agent.resolver.control_query

        async def stale(req):
            agent.ear.started_t += 1
            return await lookup(req)

        agent.resolver.control_query = stale
        await hears("Click the Search button")
        assert s.ran == []
        agent.resolver.control_query = lookup
        start = agent.ear.started_t = s.clock.now()
        await agent.tool_act(['click @"Search"'])
        await agent._heard_here("Click the Search button", start)
        assert len(s.ran) == 1

    live(check, [*NEWS, el("button", "Search", 200, 500)])


# ------------------------------------------------------------------ one click
def test_one_request_is_one_click():
    async def check(s, agent):
        says(agent, "click budget news")
        assert (await agent.tool_act(['click @"Budget 2027: what changes for small firms"']))["done"]
        for other in ('click @"Rain warning for the coast this weekend"', 'double @"Subscribe now"'):
            assert (await agent.tool_act([other]))["note"] == CLICKED_ONCE
        assert len(s.ran) == 1
        says(agent, "click the rain warning")  # new words
        assert (await agent.tool_act(['click @"Rain warning for the coast this weekend"']))["done"]
        assert len(s.ran) == 2

    live(check)


def test_a_request_for_more_gets_more():
    async def check(s, agent):
        for said in ("click both headlines", "click budget, then rain", "open the settings", "find me the rain news",
                     "click the budget news and the rain warning"):  # fmt: skip
            s.ran.clear()
            says(agent, said)
            for name in ("Budget 2027: what changes for small firms", "Rain warning for the coast this weekend"):
                assert (await agent.tool_act([f'click @"{name}"']))["done"], said
            assert len(s.ran) == 2, said

    live(check)


# ------------------------------------------------------------------ bad lines
def test_a_line_that_cannot_run_is_not_looked_up():
    async def check(s, agent):
        looked = []

        async def find(target, wait_s=None, reach=False):
            looked.append(target)

        agent._find = find
        says(agent, "find the thing")
        out = await agent.tool_act(['click @"Subscribe now" = 4'])
        assert not out["ok"] and "bad line" in out["error"] and looked == []
        for line, name in (
            ('click @"Subscribe now" button.', "Subscribe now"),
            ('click @"Download" in the second row', "Download in the second row"),
        ):
            looked.clear()
            await agent.tool_act([line])
            assert looked == [name], line

    live(check)


# ------------------------------------------------------------------ more words
def test_a_number_in_more_words():
    want = Command("pick", 12)
    for said in ("can you click number 12", "click number one two", "number 12 click", "go to number 12",
                 "Could you click number twelve please", "number one two"):  # fmt: skip
        assert numbers.command(said) == want, said
    assert numbers.command("number 12 double click") == Command("pick", 12, "double")
    for said in ("two two", "go to 12", "one two", "go to number 12 on the list", "number 12 is wrong"):
        assert numbers.command(said) is None, said


def test_more_after_a_scroll():
    for said, ask in {
        "More.": Ask("down"), "further": Ask("down"), "scroll more": Ask("down"), "up": Ask("up"),
        "Down": Ask("down"), "a bit more": Ask("down", 1, True), "a little": Ask("down", 1, True),
    }.items():  # fmt: skip
        assert scroll.command(said, "down") == ask, said
        assert scroll.command(said) is None, said
    for said in ("scroll down more", "scroll down once more", "Scroll down again"):
        assert scroll.command(said) == Ask("down"), said


def test_the_log_says_why_a_number_was_refused():
    async def check(s, agent):
        logged = []
        agent._log_here = lambda event, ok, by, started, **kw: logged.append((event, ok, kw.get("fail")))
        await ear(agent, s)("show numbers")
        await ear(agent, s)("99")
        assert logged[-1] == ("live_number", False, "no_such_number")

    live(check)
