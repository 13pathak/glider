"""Live waits that are not the model's: a click Live wrote loosely, a second
call for a refused position, and a screenshot lookup that started late."""

from __future__ import annotations

import asyncio
import time

import pytest
from test_live_agent_refs import FIXTURE, _jpeg, _session

from glider.capture.ring import FrameRing
from glider.live.agent import LIVE_PROMPT, named_click
from glider.live.resolve import Resolver
from glider.providers.base import ProviderError
from glider.types import Frame


@pytest.mark.parametrize(
    "line, mended",
    [
        ('click "Settings"', 'click @"Settings"'),
        ("click @Settings button", 'click @"Settings button"'),
        ("click Settings button.", 'click @"Settings button"'),
        ('click on "Settings"', 'click @"Settings"'),
        ("click @'Settings'", 'click @"Settings"'),
        ("click @\u201cDon\u2019t ask\u201d", 'click @"Don\'t ask"'),
        ('click @"Settings".', 'click @"Settings"'),
        ('click @"Say \\"hi\\" button"', "click @\"Say 'hi' button\""),
        ('double click "a word"', 'double @"a word"'),
        ("click t2", "click @t2"),
        ("click @t2.", "click @t2"),
        ("click Terms and conditions", 'click @"Terms and conditions"'),
    ],
)
def test_a_click_that_names_one_thing_is_understood(line, mended):
    assert named_click(line) == mended


@pytest.mark.parametrize(
    "line",
    [
        'click @"Settings"',
        "click @t1",
        "click @t1 right",
        "click @t1 x2",
        "click 640 320",
        "click (640, 320)",
        "click x=640 y=320",
        "click at 640 320",
        "click #3",
        "click here",
        "click it",
        "click left",
        "click",
        "move mouse",
        "click Settings then press enter",
        "click Search and type hello",
        'click @"A" @"B"',
        'click Settings "now"',
        'type "click Settings"',
        "press enter",
        'scroll @"the panel" 0 600',
        'drag @"a" @"b"',
    ],
)
def test_no_other_line_is_touched(line):
    assert named_click(line) == line


def _live(check):
    async def run():
        s = _session()
        ran: list[str] = []

        async def act(lines, *, control=None):
            ran.extend(lines)
            return [f"{lines[-1]} (ok)"]

        s.live_act = act
        await s.live_start()
        try:
            await check(s.live, ran)
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_a_loosely_written_click_runs_the_first_time():
    async def check(live, ran):
        for line in ('click "Jev result 1"', "click @Jev result 1", "click Jev result 1"):
            ran.clear()
            live._last_act = None
            out = await live.tool_act([line])
            assert out["ok"] and ran == ["click 952 620"], (line, out)

    _live(check)


def test_a_ref_keeps_its_click_option():
    async def check(live, ran):
        assert (await live.tool_find("Search button"))["ref"] == "t1"
        out = await live.tool_act(["click @t1 right"])
        assert out["ok"] and ran == ["click 1200 568 right"], out

    _live(check)


def test_a_loose_click_is_looked_up_never_guessed():
    async def check(live, ran):
        out = await live.tool_act(["click Purple elephant"])
        assert not out["ok"] and "could not find" in out["error"] and not ran

    _live(check)


def test_a_refused_position_asks_for_a_name_not_for_find():
    async def check(live, ran):
        out = await live.tool_act(["click 1180 566"])
        assert not out["ok"] and not ran
        assert "raw coordinates" in out["error"] and '@"Search"' in out["error"]
        assert "use find" not in out["error"] and "no find first" in out["error"]

    _live(check)
    assert "never call find before act" in LIVE_PROMPT


class Grounder:
    name = "slow"

    def __init__(self, took=0.0, pt=(50, 60), error=None):
        self.took, self.pt, self.error, self.frames, self.done = took, pt, error, [], 0

    async def locate(self, target, frame):
        self.frames.append(frame.seq)
        if self.error:
            raise self.error
        await asyncio.sleep(self.took)
        self.done += 1
        return self.pt


def _resolver(grounder, answers=lambda n: []):
    ring = FrameRing()
    ring.push(Frame(_jpeg(), 1280, 831, 0.0, changed=True))
    looks = []

    async def ax():
        looks.append(1)
        return answers(len(looks))

    return Resolver(ax, grounder, ring.newest, ring=ring), ring


def test_the_screenshot_lookup_runs_during_the_wait_not_after_it():
    async def run():
        g = Grounder(took=0.6)
        r, _ = _resolver(g)
        t = time.perf_counter()
        f = await r.find("the bell icon", wait_s=1.0)
        took = time.perf_counter() - t
        assert (f.x, f.y) == (50, 60) and len(g.frames) == 1
        assert took < 1.45  # one after the other: 1.6 s or more

    asyncio.run(run())


def test_an_early_answer_for_a_screen_that_changed_is_never_used():
    async def run():
        g = Grounder(took=0.05)
        r, ring = _resolver(g)
        lookup = asyncio.create_task(r.find("the bell icon", wait_s=0.9))
        while not g.done:
            await asyncio.sleep(0.02)
        g.pt = (400, 300)
        new = ring.push(Frame(_jpeg(), 1280, 831, 1.0, changed=True))
        f = await lookup
        assert (f.x, f.y) == (400, 300) and g.frames[-1] == new.seq

    asyncio.run(run())


def test_a_page_that_settles_during_the_wait_is_looked_at_again_at_most_once():
    async def run(paints):
        g = Grounder(took=0.3)
        r, ring = _resolver(g)
        lookup = asyncio.create_task(r.find("the bell icon", wait_s=1.6))
        for n in range(paints):
            await asyncio.sleep(0.4)
            new = ring.push(Frame(_jpeg(), 1280, 831, 1.0 + n, changed=True))
        assert await lookup is not None
        assert g.frames[-1] == new.seq
        return len(g.frames)

    assert asyncio.run(run(1)) == 2  # the page before it loaded, and after
    assert asyncio.run(run(3)) <= 3  # two during the wait, one at its end


def test_no_early_lookup_on_a_moving_screen_or_after_one_look():
    async def run():
        # The control shows up at the second look: no call was spent.
        g = Grounder()
        r, _ = _resolver(g, lambda n: FIXTURE if n > 1 else [])
        assert (await r.find("Search button", wait_s=1.0)).via == "ax"
        assert not g.frames
        # Every look sees another screen: only the call at the end.
        g = Grounder()
        holder = {}

        def moving(n):
            holder["ring"].push(Frame(_jpeg(), 1280, 831, float(n), changed=True))
            return []

        r, holder["ring"] = _resolver(g, moving)
        assert await r.find("the bell icon", wait_s=0.5) is not None
        assert len(g.frames) == 1

    asyncio.run(run())


def test_a_control_that_appears_stops_the_early_lookup():
    async def run():
        g = Grounder(took=5)
        r, _ = _resolver(g, lambda n: FIXTURE if n > 3 else [])
        f = await r.find("Search button", wait_s=1.5)
        assert f.via == "ax" and len(g.frames) == 1
        await asyncio.sleep(0)
        assert g.done == 0
        assert len(asyncio.all_tasks()) == 1  # cancelled, not left running

    asyncio.run(run())


def test_a_key_over_its_limit_is_said_and_logged():
    r, _ = _resolver(Grounder(error=ProviderError("HTTP 429", status=429)))
    assert asyncio.run(r.find("the bell icon", wait_s=0)) is None
    assert r.limited and "limit" in r.why_missed("the bell icon")
    r.grounder = Grounder(pt=None)
    assert asyncio.run(r.find("the bell icon", wait_s=0)) is None
    assert not r.limited and r.why_missed("the bell icon") == ""
