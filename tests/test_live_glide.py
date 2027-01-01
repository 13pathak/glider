""" "Keep scrolling" and "mouse scroll": said once, the page moves by itself."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from test_live_cursor import screen
from test_live_grid import ear
from test_live_numbers import NEWS, live, says
from test_live_scroll import POSTS, Site

from glider.live import glide, scroll
from glider.live.agent import EAR_DID, GLIDING, LiveEvent
from glider.live.glide import Ask, command, line, mouse_speed, speed


# ------------------------------------------------------------------ words
@pytest.mark.parametrize(
    "said, ask",
    [
        ("Keep scrolling.", Ask("on")), ("please keep on scrolling down", Ask("on", "down")),
        ("Keep scrolling up", Ask("on", "up")), ("scroll slowly", Ask("on", pace=-1)),
        ("scroll down slowly", Ask("on", "down", -1)), ("Auto scroll", Ask("on")), ("auto-scroll fast", Ask("on", pace=2)),
        ("scroll until I say stop", Ask("on")), ("keep scrolling until I tell you to stop", Ask("on")),
        ("Mouse scroll.", Ask("mouse")), ("scroll with my mouse", Ask("mouse")), ("start mouse scrolling", Ask("mouse")),
    ],
)  # fmt: skip
def test_it_is_asked_for(said, ask):
    assert command(said) == ask


def test_while_it_runs_a_word_is_enough():
    for said, ask in {
        "Stop.": Ask("stop"), "stop scrolling": Ask("stop"), "that's enough": Ask("stop"), "mouse scroll off": Ask("stop"),
        "Wait.": Ask("wait"), "hold on a second": Ask("wait"), "pause": Ask("wait"),
        "go on": Ask("go"), "Continue.": Ask("go"), "keep going up": Ask("go", "up"),
        "Faster!": Ask("pace", pace=1), "a bit faster": Ask("pace", pace=1), "much slower": Ask("pace", pace=-2),
        "Foster.": Ask("pace", pace=1), "Floor.": Ask("pace", pace=-1),
        "slow down": Ask("pace", pace=-1), "too fast": Ask("pace", pace=-1),
        "up": Ask("way", "up"), "go down": Ask("way", "down"), "the other way": Ask("way", "turn"),
    }.items():  # fmt: skip
        assert command(said, on=True) == ask, said
        assert command(said) is None, said
    assert command("keep going", lately=True) == Ask("go") and command("continue", lately=True) is None
    for said in ("scroll down", "scroll up two posts", "next", "show numbers", "wait for the page to load",
                 "stop the video", "go on to the next tab", "keep scrolling to the comments"):  # fmt: skip
        assert command(said, on=True) is None, said


def test_the_models_lines():
    assert line("keep scrolling down") == Ask("on", "down") and line("mouse scroll") == Ask("mouse")
    assert line("scroll faster").pace == 1 and line("stop scrolling") == Ask("stop")
    for other in ("scroll down", "scroll up 2", "wait 1200", 'click @"Stop"', 'type "keep scrolling"', "press down"):
        assert line(other) is None, other


def test_the_mouse_rests_in_the_middle_and_is_faster_further_out():
    at = lambda y: mouse_speed(y, 540, 460)  # noqa: E731
    assert at(540) == at(580) == at(500) == 0  # it rests
    assert 0 < at(620) < at(760) < at(900) and at(320) == -at(760)
    assert at(540 + 400) == -at(540 - 400) == glide.MOUSE_TOP, "the most, still on the page"


# ------------------------------------------------------------------ in Live
class Hand:
    def __init__(self, site):
        self.site, self.units, self.down, self.front = site, [], frozenset(), 1

    def turn(self, units):
        self.units.append(units)
        self.site.y = min(max(self.site.y + units, 0), self.site.length)

    def pressed(self):
        return self.down

    def window(self):
        return self.front


def on(monkeypatch, s, agent, site):
    """A Windows screen that shows `site`, and hands that do nothing yet."""
    hand = Hand(site)
    at, _ = screen(monkeypatch, s)
    moves = s.live_act

    async def act(lines, **kw):
        w = lines[-1].split()
        if w[0] != "scroll":
            return await moves(lines, **kw)
        await site.wheel(int(w[1]), int(w[2]), int(w[4]))
        s.ran.append(lines[-1])
        return [f"{lines[-1]} (ok)"]

    async def areas(full=False):
        return await site.read(full)

    s.live_act, s.areas, s.reads_pages = act, areas, lambda: True
    agent._frame_size = lambda: (1920, 1200)
    monkeypatch.setattr(glide, "hand", lambda: hand)
    monkeypatch.setattr(glide, "TICK_S", 0.004)
    monkeypatch.setattr(glide, "LOOK_S", 0.03)
    monkeypatch.setattr(glide, "PACE", 2000.0)
    monkeypatch.setattr(glide, "POST_S", 0.02)
    monkeypatch.setattr(glide, "SCREEN_S", 0.02)
    monkeypatch.setattr(glide, "END_WAIT_S", 0.02)
    monkeypatch.setattr(scroll, "SETTLE_S", 0)
    monkeypatch.setattr(scroll, "SETTLE_MAX_S", 0.05)
    monkeypatch.setattr(scroll, "STILL_S", 0)
    return hand, at, ear(agent, s)


async def until(true, s=3.0):
    # Not a count of sleeps: Windows' clock moves 15 ms at a time, and Python
    # 3.12 returns from a shorter sleep at once.
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        if true():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("it never came to that")


def test_a_page_moves_until_stop(monkeypatch):
    async def check(s, agent):
        site = Site()
        hand, at, hears = on(monkeypatch, s, agent, site)
        await hears("Keep scrolling.")
        await until(lambda: site.y > 60)
        assert min(hand.units) >= glide.CHUNK and s.ran == [], "smooth, and the mouse is on the page already"
        assert (await agent.tool_act(["scroll down", "wait 1200", "scroll down"]))["note"] == EAR_DID
        assert agent.glide is not None, "the model heard it too: that must not end it"
        await hears("Wait.")
        y = site.y
        await asyncio.sleep(0.05)
        assert site.y == y
        await hears("Go on.")
        await until(lambda: site.y > y + 20)
        await hears("up")
        y = site.y
        await until(lambda: site.y < y)
        await hears("Stop.")
        y = site.y
        await asyncio.sleep(0.05)
        assert site.y == y and agent.glide is None
        await hears("keep going")
        assert agent.glide.way == "up"

    live(check)


def test_faster_and_slower(monkeypatch):
    async def check(s, agent):
        _, _, hears = on(monkeypatch, s, agent, Site())
        await hears("scroll slowly")
        assert agent.glide.pace == -1
        await hears("faster")
        await hears("much faster")
        assert agent.glide.pace == 2 and speed(2) > speed(1) > speed(0)
        for _ in range(12):
            await hears("slower")
        assert agent.glide.pace == glide.SLOWEST

    live(check)


def test_the_model_changes_the_pace_once_for_one_request(monkeypatch):
    async def check(s, agent):
        on(monkeypatch, s, agent, Site())
        agent.ear = None
        says(agent, "keep scrolling")
        assert (await agent.tool_act(["keep scrolling down"]))["ok"] and agent.glide.pace == 0
        says(agent, "faster")
        assert not (await agent.tool_act(["scroll faster"])).get("repeat")
        for _ in range(9):
            assert (await agent.tool_act(["scroll faster"]))["repeat"]
        assert agent.glide.pace == 1
        says(agent, "slower")
        assert (await agent.tool_act(["scroll slower"]))["ok"] and agent.glide.pace == 0
        says(agent, "keep scrolling slowly")
        for _ in range(3):
            assert (await agent.tool_act(["keep scrolling slowly"]))["ok"]
        assert agent.glide.pace == -1

    live(check)


def test_a_feed_stops_at_each_post_until_its_end(monkeypatch):
    async def check(s, agent):
        site = Site(POSTS, 66)
        hand, _, hears = on(monkeypatch, s, agent, site)
        tops = []
        post = agent._next_post

        async def watched(way):
            status = await post(way)
            tops.append(site.at_top())
            return status

        agent._next_post = watched
        site.length = 6000
        await hears("Keep scrolling down.")
        await until(lambda: len(tops) > 5)
        assert hand.units == [] and all(-5 <= t <= 60 for t in tops[1:6]), tops
        await until(lambda: agent.glide is None, 20)
        assert s.told[-1] == "That is the end"

    live(check)


def test_a_page_says_when_it_ends(monkeypatch):
    async def check(s, agent):
        site = Site()
        site.length = 400
        _, _, hears = on(monkeypatch, s, agent, site)
        await hears("Keep scrolling.")
        await until(lambda: agent.glide is None, 6)
        assert s.told[-1] == "That is the end" and site.y == 400

    live(check)


def test_the_users_own_hands_pause_it(monkeypatch):
    async def check(s, agent):
        site = Site()
        hand, at, hears = on(monkeypatch, s, agent, site)
        hand.down = frozenset({0x41})  # down since before it began
        await hears("Keep scrolling.")
        await until(lambda: site.y > 60)

        def mouse():
            at[0] += 80

        def key():
            hand.down = frozenset({0x42})

        def window():
            hand.front = 2

        for touch in (mouse, key, window):
            assert not agent.glide.waits
            touch()
            await until(lambda: agent.glide.waits)
            y = site.y
            await asyncio.sleep(0.03)
            assert site.y == y and s.told[-1].startswith("Paused")
            await hears("continue")
            await until(lambda y=y: site.y > y)

    live(check)


def test_anything_else_ends_it(monkeypatch):
    async def check(s, agent):
        site = Site()
        _, _, hears = on(monkeypatch, s, agent, site)
        for end in ("Show numbers.", "scroll up", "move cursor right", None, "stop"):
            await hears("Keep scrolling.")
            assert agent.glide is not None
            if end is None:
                agent.ear = None
                says(agent, "press enter")
                s.live_act, was = (lambda lines, **kw: ok(lines)), s.live_act
                assert (await agent.tool_act(["press enter"]))["ok"]
                s.live_act = was
                hears = ear(agent, s)
            elif end == "stop":
                await s.stop()  # Esc twice
                await asyncio.sleep(0.01)
            else:
                await hears(end)
            assert agent.glide is None, end
            y = site.y
            await asyncio.sleep(0.03)
            assert site.y == y, end

    live(check)


async def ok(lines):
    return [f"{lines[-1]} (ok)"]


def test_a_task_that_acts_ends_it(monkeypatch):
    async def check(s, agent):
        site = Site()
        _, _, hears = on(monkeypatch, s, agent, site)
        await hears("Keep scrolling.")
        with s.live_turn() as held:
            assert held
            await until(lambda: agent.glide is None)

    live(check)


def test_talk_and_noise_do_not_end_it(monkeypatch):
    async def check(s, agent):
        _, _, hears = on(monkeypatch, s, agent, Site())
        await hears("Keep scrolling.")
        await hears("what a lovely picture")
        says(agent, "what a lovely picture")
        assert (await agent.tool_act(["scroll down"]))["note"] == GLIDING
        assert agent.glide is not None and agent.frame_gap() >= 10

    live(check)


def test_the_mouse_moves_the_page(monkeypatch):
    async def check(s, agent):
        site = Site()
        site.y = 5000
        hand, at, hears = on(monkeypatch, s, agent, site)
        at[:] = [40, 40]
        await hears("Mouse scroll.")
        await until(lambda: agent.glide is not None and agent.glide.home is not None)
        middle = at[1]
        assert middle > 400 and s.ran[-1].startswith("move ")
        await asyncio.sleep(0.03)
        assert site.y == 5000, "it rests in the middle"
        at[1] = middle + 200
        await until(lambda: site.y > 5030)
        at[1] = middle - 300
        await until(lambda: site.y < 4990)
        at[1] = middle
        hand.down = frozenset({1})
        await until(lambda: agent.glide is None)
        assert s.told[-1] == "Mouse scroll is off"

    live(check)


def test_the_model_can_start_and_stop_it(monkeypatch):
    async def check(s, agent):
        site = Site()
        on(monkeypatch, s, agent, site)
        agent.ear = None
        says(agent, "could you keep the page moving")
        assert (await agent.tool_act(["keep scrolling down"]))["ok"]
        await until(lambda: site.y > 20)
        assert (await agent.tool_act(["scroll faster"]))["ok"] and agent.glide.pace == 1
        # No speech model here: "stop" need not wait for the live model.
        await agent._on_event(LiveEvent("transcript_in", text="Stop.", final=True))
        assert agent.glide is None
        # The old way to keep scrolling, several scrolls at once, starts it too.
        says(agent, "keep scrolling")
        assert (await agent.tool_act(["scroll down", "wait 1200", "scroll down"]))["ok"]
        assert agent.glide is not None

    live(check)


def test_where_it_cannot_run_the_model_scrolls_as_before():
    async def check(s, agent):
        assert agent._glide_ask("keep scrolling") is None
        out = await agent.tool_act(["keep scrolling"])
        assert not out["ok"] and "error" in out

    live(check)


# ------------------------------------------------------------------ numbers
def test_old_words_do_not_number_everything_anew(monkeypatch):
    """24 Dec 2026: "show numbers", drawn; while the user read one out the
    model asked for them again, and the number counted as said too early."""

    async def check(s, agent):
        agent.ear = SimpleNamespace(started_t=s.clock.now(), starts=1)
        agent._heard = "show numbers"
        agent._heard_from = s.clock.now()
        await agent._heard_here("Show numbers.", s.clock.now())
        drawn = len(s.drawn)
        await asyncio.sleep(0.02)
        agent.ear.started_t = began = s.clock.now()  # "seven", not heard to its end
        agent.ear.starts += 1
        await agent.tool_act(["show numbers"])
        assert len(s.drawn) == drawn
        await agent._heard_here("two", began)
        assert s.ran and s.ran[-1].startswith("click ")

    live(check, NEWS)


def test_the_same_numbers_drawn_again_keep_their_meaning():
    async def check(s, agent):
        agent.ear = SimpleNamespace(started_t=s.clock.now(), starts=1)
        await agent._heard_here("Show numbers.", s.clock.now())
        await asyncio.sleep(0.02)
        began = s.clock.now()
        await asyncio.sleep(0.02)
        with s.live_turn():
            await agent._number(agent_show())
        assert agent.board.shown_at > began > agent.board.read_at
        await agent._heard_here("two", began)
        assert s.ran and s.ran[-1].startswith("click ")
        # Another page: the number the user read is gone.
        s.ran.clear()
        await agent._heard_here("Show numbers.", s.clock.now())
        await asyncio.sleep(0.02)
        began = s.clock.now()
        await asyncio.sleep(0.02)
        s.rows.pop(2)
        with s.live_turn():
            await agent._number(agent_show())
        await agent._heard_here("two", began)
        assert s.ran == []

    live(check, NEWS)


def agent_show():
    from glider.live.numbers import Command

    return Command("show")


# ------------------------------------------------------------------ the list
def _listed(name):
    """(table heading, phrase) for each command in a file's tables."""
    import re
    from pathlib import Path

    text = (Path(__file__).parent.parent / name).read_text(encoding="utf-8")
    heads = ""
    for row in re.findall(r"^\| (.+?) \|", text, re.M):
        if '"' not in row:
            heads = row
        yield from ((heads, said) for said in re.findall(r'"([^"]+)"', row))


@pytest.mark.parametrize("name", ["README.md", "VOICE-COMMANDS.md"])
def test_every_command_on_the_list_is_understood(name):
    """For users: what the tables say must work as said."""
    from glider import instant
    from glider.live import cursor, desktops, everyday, jump, later, learned, numbers, shot, tabs, windows
    from glider.live.cursor import Ask as Move

    seen = 0
    for heads, said in _listed(name):
        seen += 1
        if "it moves" in heads:
            known = command(said, on=True)
        elif "numbers show" in heads or "grid shows" in heads:
            known = numbers.command(said, shown=True, grid="grid" in heads)
        elif "Right after a move" in heads:
            known = cursor.command(said, Move(1, 0)) or cursor.click(said, moved=True)
        elif "or type" in heads:
            known = instant.match(said, platform="windows", app="chrome.exe")
        else:
            known = command(said) or numbers.command(said, shown=False) or scroll.command(said)
            known = known or desktops.command(said) or tabs.command(said) or shot.command(said)
            known = known or everyday.command(said) or jump.command(said) or later.drops(said) or None
            known = known or everyday.command(later.after(said) or "")
            known = known or windows.command(said)
            known = known or cursor.click(said) or cursor.command(said) or learned.command(said)
        assert known is not None, (heads, said)
    assert seen > 40


def test_the_readme_lists_every_command():
    front = {said.casefold() for _, said in _listed("README.md")}
    guide = {said.casefold() for _, said in _listed("VOICE-COMMANDS.md")}
    assert guide == front
