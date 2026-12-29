"""The mouse by voice: "move cursor right", "a bit more", "too far"."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from test_live_numbers import live, says

from glider.live import shot
from glider.live.agent import EAR_DID
from glider.live.cursor import Ask, command, length, line, target

RIGHT = Ask(1, 0)


@pytest.mark.parametrize(
    "said, want",
    [
        ("Move cursor to right.", RIGHT),  # the user's words, 23 Dec 2026
        ("Move cursor to the far right.", Ask(1, 0, "far")),
        ("move the mouse a little to the left", Ask(-1, 0, "little")),
        ("Cursor up", Ask(0, -1)), ("nudge the pointer down a bit", Ask(0, 1, "little")),
        ("move cursor write", RIGHT), ("Move the curser right please", RIGHT),
        ("move the mouse pointer a lot to the right", Ask(1, 0, "lot")),
        ("move cursor all the way down", Ask(0, 1, "far")),
        ("move cursor to the right of the screen", Ask(1, 0, "far")),
        ("move cursor to the top right corner", Ask(1, -1, "far")),
        ("put the mouse in the middle of the screen", Ask(size="far", center=True)),
        ("move cursor two hundred and fifty pixels right", Ask(1, 0, "px", 250)),
        ("move the cursor right 3 times", Ask(1, 0, "step", 3)),
        ("Move the cursor right and down", Ask(1, 1)),
    ],
)  # fmt: skip
def test_a_direction_is_understood(said, want):
    assert command(said) == want
    assert line(want.line) == (want if want.size == "px" or want.n == 1 else Ask(want.dx, want.dy))


def test_other_words_move_no_mouse():
    for said in ("move cursor to comments", "move the cursor to the right of the search box", "move cursor", "right",
                 "move down", "scroll down", "a bit more", "right click", "move the window right", "mouse settings",
                 "next desktop", "open the cursor app", "move cursor to the right button", "move cursor 40 times right"):  # fmt: skip
        assert command(said) is None, said


def test_after_a_move_the_direction_is_enough():
    for said, want in {
        "A bit more.": Ask(1, 0, "little"),
        "more": RIGHT,
        "again": RIGHT,
        "left": Ask(-1, 0),
        "up a little": Ask(0, -1, "little"),
        "move down": Ask(0, 1),
        "back": Ask(-1, 0),
        "Too far.": Ask(-1, 0, "half"),
        "That's too far": Ask(-1, 0, "half"),
    }.items():
        assert command(said, RIGHT) == want, said
    for said in ("go back", "go down", "page down", "scroll up", "next", "right click", "no", "it", "top comment"):
        assert command(said, RIGHT) is None, said
    assert command("more", Ask(1, 0, "far")) is None  # there is no more


def test_the_models_lines():
    for text in ("cursor right", 'move @"right"', "move right", "move cursor to the right"):
        assert line(text) == RIGHT, text
    for text in ('move @"far right"', "cursor far right", "move to the far right"):
        assert line(text) == Ask(1, 0, "far"), text
    assert line("cursor right 200") == line("cursor right 200 pixels") == Ask(1, 0, "px", 200)
    for text in ("move 640 360", 'move @"comments"', 'move @"right arrow"', 'click @"right"', "hold mouse", "move @t7",
                 "scroll down", 'type "cursor right"', "desktop right"):  # fmt: skip
        assert line(text) is None, text


def test_where_it_goes():
    screen = (0, 0, 1920, 1080)
    assert target(RIGHT, (900, 500), screen) == (1140, 500, 240)
    assert target(Ask(-1, 0, "little"), (900, 500), screen)[:2] == (852, 500)
    assert target(Ask(1, 0, "far"), (900, 500), screen)[:2] == (1889, 500)
    assert target(Ask(1, -1, "far"), (900, 500), screen)[:2] == (1889, 30)
    assert target(Ask(size="far", center=True), (5, 5), screen)[:2] == (960, 540)
    # Said again there, or from beyond: to the edge itself, and never back.
    for at in ((900, 1049), (900, 1046), (900, 1075)):
        assert target(Ask(0, 1, "far"), at, screen)[:2] == (900, 1079), at
    assert target(Ask(1, 0, "far"), (900, 1049), screen)[:2] == (1889, 1049)
    assert target(Ask(1, -1, "far"), (1889, 500), screen)[:2] == (1889, 30)
    assert target(Ask(1, -1, "far"), (1889, 30), screen)[:2] == (1919, 0)
    assert target(RIGHT, (1900, 500), screen)[:2] == (1919, 500)  # never off the screen
    assert target(Ask(0, 1, "px", 9999), (900, 500), screen)[:2] == (900, 1079)
    # A second screen on the left, and a mouse that is on neither.
    assert target(RIGHT, (-1000, 500), (-1920, 0, 0, 1080))[:2] == (-760, 500)
    assert target(Ask(0, 1), (3000, 500), screen)[:2] == (1919, 740)
    assert length(Ask(1, 0, "step", 3), 1920) == 720
    # "Too far" goes half of it back, then half of that: any place in a few words.
    assert target(Ask(-1, 0, "half"), (1140, 500), screen, 240) == (1020, 500, 120)
    assert target(Ask(1, 0, "half"), (1020, 500), screen, 120) == (1080, 500, 60)


def screen(monkeypatch, s, mouse=(900, 500), size=(1920, 1080)):
    """A Windows screen whose mouse goes where Glider moves it."""
    at = [*mouse]
    frame = s.ring.newest()
    act = s.live_act

    async def moves(lines, **kw):
        verb, x, y = lines[-1].split()
        assert verb in ("move", "click") and 0 <= int(x) < frame.width and 0 <= int(y) < frame.height
        at[:] = [round((int(x) + 0.5) * size[0] / frame.width), round((int(y) + 0.5) * size[1] / frame.height)]
        return await act(lines, **kw)

    s.live_act, s.platform, s.takes_shots = moves, "windows", lambda: True
    s.display_rect = lambda frame: (0, 0, *size)
    monkeypatch.setattr(shot, "cursor", lambda: tuple(at))
    near = lambda x, y: abs(at[0] - x) <= 3 and abs(at[1] - y) <= 3  # noqa: E731
    return at, near


def test_it_moves_once_and_goes_on_from_there(monkeypatch):
    async def check(s, agent):
        at, near = screen(monkeypatch, s)
        agent.ear = SimpleNamespace(started_t=s.clock.now(), starts=1)

        async def hears(text):
            agent.ear.started_t = s.clock.now()
            agent.ear.starts += 1
            await agent._heard_here(text, agent.ear.started_t)

        await hears("Move cursor to the right.")
        assert near(1140, 500), at
        # The model heard it too, and calls a second later.
        for late in ("cursor right", 'move @"right"'):
            assert (await agent.tool_act([late]))["note"] == EAR_DID and len(s.ran) == 1
        await hears("A bit more.")
        assert near(1188, 500), at
        await hears("Move cursor right.")
        await hears("Too far.")
        assert near(1308, 500), at
        await hears("Too far.")
        assert near(1368, 500), at
        await hears("Move cursor to the far left.")
        assert near(30, 500) and not s.told, at
        await hears("Move cursor to the far left.")
        assert near(0, 500) and not s.told, at

    live(check)


def test_the_models_move_is_done_once_too(monkeypatch):
    async def check(s, agent):
        at, near = screen(monkeypatch, s)
        started = s.clock.now() - 1
        says(agent, "Move cursor to right.")
        assert (await agent.tool_act(['move @"right"']))["ok"] and near(1140, 500), at
        assert (await agent.tool_act(['move @"right"']))["repeat"] is True
        await agent._heard_here("Move cursor to right.", started)  # understood here only now
        assert near(1140, 500) and len(s.ran) == 1, at
        says(agent, "once more, and down")
        out = await agent.tool_act(["cursor right", "cursor down a little"])
        assert out["ok"] and out["done"] == ["cursor right (ok)", "cursor down a little (ok)"] and near(1380, 548), at

    live(check)


def test_again_goes_on_with_the_later_of_a_scroll_and_a_move(monkeypatch):
    async def check(s, agent):
        at, near = screen(monkeypatch, s)
        scrolled = []

        async def hears(text):
            await asyncio.sleep(0.02)  # the clock's own step
            await agent._heard_here(text, s.clock.now())

        async def scroll(ask, by="model", started=None):
            scrolled.append(ask.way)
            agent._last_way = (s.clock.now(), ask.way)
            return "scroll (ok)"

        agent._scroll = scroll
        await hears("Scroll down.")
        await hears("again")
        assert scrolled == ["down", "down"] and not s.ran
        await hears("Move the mouse up.")
        await hears("again")
        assert near(900, 20) and len(scrolled) == 2, at
        await hears("scroll down")
        await hears("again")
        assert len(scrolled) == 4 and len(s.ran) == 2

    live(check)


def test_without_a_model_it_moves_too_and_what_cannot_be_is_said(monkeypatch):
    async def check(s, agent):
        _, near = screen(monkeypatch, s)
        agent.offline = True
        await agent._heard_here("Move cursor down.", s.clock.now())
        assert near(900, 740) and not s.told
        monkeypatch.setattr(shot, "cursor", lambda: None)
        await agent._heard_here("Move cursor down.", s.clock.now())
        assert "the mouse is used by voice only while" in s.told[-1].lower() and len(s.ran) == 1
        out = await agent.tool_act(["cursor down"])
        assert not out["ok"] and len(s.ran) == 1

    live(check)
