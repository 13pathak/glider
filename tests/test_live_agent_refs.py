"""Tests for LiveAgent target reference resolution in act() command lines."""

from __future__ import annotations

import asyncio
import sys
from io import BytesIO

from PIL import Image

from glider.config import Config
from glider.server.session import Session
from glider.types import Frame

FIXTURE = [
    dict(role="AXTextField", placeholder="Search", id="search-field", x=907, y=558, w=259, h=20),
    dict(role="AXButton", label="Search", id="search-button", x=1172, y=558, w=57, h=20),
    dict(role="AXButton", title="Jev result 1", id="result-1", x=907, y=612, w=90, h=16),
]


def _jpeg(w: int = 1280, h: int = 831) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), "black").save(buf, "JPEG")
    return buf.getvalue()


def _session() -> Session:
    cfg = Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture")
    s = Session(cfg)
    s.capabilities = {"ax.query"}
    s.ring.push(Frame(_jpeg(), 1280, 831, s.clock.now()))

    async def ax_query():
        return FIXTURE

    s.ax_query = ax_query
    return s


def test_text_commands_keep_at_refs_and_emails_verbatim():
    async def run():
        s = _session()
        await s.live_start()
        try:
            a = s.live
            found = await a.tool_find("Search button")
            assert found["ref"] == "t1"

            # Typing a word glued to @t1 (as in an address) or text mentioning @t1 / @"..." must not fail or substitute coordinates.
            for line in (
                'type "alice@t1"',
                'type "bob@t99, hi"',
                'type "ping @t1"',
                "type 'ask @\"Search button\"'",
                'say "Look at @t1"',
            ):
                resolved, err = await a._resolve_line(line)
                assert err is None, (line, err)
                assert resolved == line
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_drag_resolves_both_target_refs():
    async def run():
        s = _session()
        await s.live_start()
        try:
            a = s.live
            # Two inline @"..." descriptions in one drag line.
            resolved, err = await a._resolve_line('drag @"search field" @"Search button"')
            assert err is None, err
            assert resolved == "drag 1036 568 1200 568"

            # Two @tN refs in one drag line.
            resolved_refs, err_refs = await a._resolve_line("drag @t1 @t2")
            assert err_refs is None, err_refs
            assert resolved_refs == "drag 1036 568 1200 568"
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_point_resolves_target_refs():
    # point shows a place (Guide); its @tN and @"..." expand like a click's.
    async def run():
        s = _session()
        await s.live_start()
        try:
            a = s.live
            found = await a.tool_find("Search button")
            resolved, err = await a._resolve_line(f"point @{found['ref']}")
            assert err is None, err
            assert resolved == "point 1200 568"
            resolved, err = await a._resolve_line('point @"search field"')
            assert err is None, err
            assert resolved == "point 1036 568"
            resolved, err = await a._resolve_line('point @t1 "Press here, not @t2"')
            assert err is None, err
            assert resolved == 'point 1200 568 "Press here, not @t2"'
            # A point instruction is text: an @ inside it stays as written.
            resolved, err = await a._resolve_line('point "see @t1"')
            assert err is None, err
            assert resolved == 'point "see @t1"'
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_drag_rejects_ungrounded_destination_coordinates():
    async def run():
        s = _session()
        await s.live_start()
        try:
            a = s.live
            found = await a.tool_find("Search button")
            for bad in (f"drag @{found['ref']} 100 100", "drag 1200 568 100 100"):
                resolved, err = await a._resolve_line(bad)
                assert resolved is None, bad
                assert err is not None and "raw coordinates" in err, (bad, err)
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_page_scrolls_need_no_target_and_move_half_a_screen():
    async def run():
        s = _session()
        calls = []

        async def ax_query():
            calls.append(1)
            return FIXTURE

        s.ax_query = ax_query
        await s.live_start()
        try:
            a = s.live
            out = {
                line: await a._resolve_line(line)
                for line in ("scroll down", "scroll up 2", "Scroll Down 99", "scroll left")
            }
        finally:
            await s.live_stop()
        return out, calls

    out, calls = asyncio.run(run())
    assert out["scroll down"] == ("scroll 640 415 0 480", None)
    assert out["scroll up 2"] == ("scroll 640 415 0 -960", None)
    assert out["Scroll Down 99"] == ("scroll 640 415 0 4800", None)  # at most 10 steps
    assert out["scroll left"] == ("scroll 640 415 -480 0", None)
    assert not calls, "a page scroll looks nothing up"


def test_a_lookup_on_a_still_screen_does_not_wait_and_a_changing_one_does():
    from glider.live import agent as agent_mod

    async def run():
        s = _session()
        await s.live_start()
        try:
            a = s.live
            now = s.clock.now()
            s.ring.last_changed_t = now - 5
            still = a._find_wait()
            s.ring.last_changed_t = now
            changing = a._find_wait()
            s.ring.last_changed_t = now - 5
            a.last_act_t = s.clock.now()  # acted after the newest frame
            after_act = a._find_wait()
        finally:
            await s.live_stop()
        return still, changing, after_act

    still, changing, after_act = asyncio.run(run())
    assert still == 0.0
    assert changing == after_act == agent_mod.FIND_WAIT_S


def test_failed_calls_are_logged_by_kind_never_by_text():
    from glider.live.agent import BARGED_IN, HEARD_STOP, fail_kind

    assert fail_kind("could not find 'Post button' on screen") == "not_found"
    assert fail_kind("'click 1 2': use @\"description\" or a find ref, not raw coordinates") == "raw_coordinates"
    assert fail_kind("bad line 'scroll x': scroll needs X Y DX DY") == "bad_line"
    assert fail_kind("busy: another action is running (task stop to cancel it)") == "busy"
    assert fail_kind(HEARD_STOP) == "heard_stop"
    assert fail_kind(BARGED_IN) == "barged_in"
    assert fail_kind("TimeoutError: ") == "TimeoutError"
    assert fail_kind("something new with secret words") == "other"
    # The client's refusal code, never its message.
    assert fail_kind("click 810 725 (error: stale_target: the frame changed under 'Secret')") == "stale_target"
    assert fail_kind("click 810 725 (error: background_focus)") == "background_focus"
    assert fail_kind("click 1 2 (error: Secret words here)") == "other"


def test_the_live_prompt_says_to_keep_scrolling_and_the_batch_runs():
    from glider.commands import parse_line
    from glider.live.agent import ACT_LINE_LIMIT, LIVE_PROMPT

    if sys.platform == "win32":  # one line starts it there (live/glide.py)
        assert "keep scrolling down" in LIVE_PROMPT and "stop scrolling" in LIVE_PROMPT
        return
    assert "never stop after one scroll" in LIVE_PROMPT
    batch = ["scroll down", "wait 1200", "scroll down", "wait 1200", "scroll down"]
    assert len(batch) <= ACT_LINE_LIMIT
    assert parse_line("wait 1200") is not None


def test_right_click_wording_resolves_to_a_right_click():
    from glider.live.agent import click_words

    assert click_words('right click @"Chat"') == 'rightclick @"Chat"'
    assert click_words("Right-click @t1") == "rightclick @t1"
    assert click_words('right @"Chat"') == 'rightclick @"Chat"'
    assert click_words('left click @"Chat"') == 'click @"Chat"'
    assert click_words('double click @"Chat"') == 'double @"Chat"'
    assert click_words("press right") == "press right"

    async def run():
        s = _session()
        await s.live_start()
        try:
            resolved, err = await s.live._resolve_line('right click @"Search button"')
            assert err is None, err
            assert resolved.startswith("rightclick ")
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_raw_coordinates_get_the_nearest_named_controls():
    async def run():
        s = _session()
        await s.live_start()
        try:
            resolved, err = await s.live._resolve_line("click 1180 566")  # on the Search button
            assert resolved is None
            assert "raw coordinates" in err
            assert err.index('@"Search"') < err.index('@"Jev result 1"')
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_only_key_names_of_presses_are_logged():
    from glider.live.agent import pressed_keys

    lines = ["press ctrl+t", 'type "secret words"', "press #12", "press Ctrl + Shift + T", "key enter"]
    assert pressed_keys(lines) == ["ctrl+t", "ctrl+shift+t", "enter"]
