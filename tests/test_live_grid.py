""" "Show grid": two numbers and "click" reach any spot; "click here"."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from test_live_clicks import FILES, el
from test_live_cursor import screen
from test_live_numbers import live, says

from glider.live import cursor, grid, numbers, shot
from glider.live.agent import EAR_DID
from glider.live.cursor import PICKED, Click, click
from glider.live.numbers import Command, command, line


# ------------------------------------------------------------------ words
def test_the_grid_is_asked_for():
    for said in (
        "Show grid.",
        "show me the grid",
        "Grid",
        "mouse grid",
        "Bring up the numbered grid",
        "show the grid again",
    ):
        assert command(said, shown=False) == Command("grid"), said
    for said in ("hide grid", "Close the grid.", "grid off"):
        assert command(said, shown=False) == Command("hide"), said
    for said in ("back", "go back", "zoom out", "wrong one"):
        assert command(said, grid=True) == Command("back") and command(said) is None, said
    for said in ("show the grid view", "electricity grid", "grid seven", "show me the great wall"):
        assert command(said, shown=False) is None, said
    for heard in (
        "Sure grid.",
        "Shogrid",
        "Short grid.",
        "Sure the grid",
        "show grit",
        "grid on",
        "Show great.",
        "Show good",
        "So grid.",
        "Show greed",
    ):
        assert command(heard, shown=False) == Command("grid"), heard
    for heard in ("High grid.", "Hybrid"):
        assert command(heard, grid=True) == Command("hide") and command(heard, shown=False) is None, heard
    for said in (
        "sure",
        "sure, great",
        "sure, good",
        "so good",
        "show great posts",
        "should the grid stay",
        "the short grid is better",
        "hybrid cars",
    ):
        assert command(said, grid=True) is None, said
    assert command("twelve").clicks is command("pick 12").clicks is False
    assert command("click 12").clicks is command("double click 12").clicks is True
    assert line("show grid") == Command("grid") and line("grid back") == Command("back")
    assert line("grid 47") == line("grid number 47") == Command("pick", 47) and not line("grid 47").clicks


def test_a_part_of_a_square_is_named_with_its_number():
    for said in (
        "53A",
        "53 a.",
        "53-A",
        "fifty-three A",
        "Fifty three a",
        "number 53 A",
        "go to number 53A",
        "53 top left",
    ):
        assert command(said, grid=True) == Command("pick", 53, part="A"), said
        assert not command(said, grid=True).clicks and command(said) is None, said
    for said, verb in (
        ("Click 53 B.", "click"),
        ("double click 53B", "double"),
        ("right click fifty three b", "rightclick"),
    ):
        cmd = command(said, grid=True)
        assert cmd == Command("pick", 53, verb, part="B") and cmd.clicks, said
    assert command("Fifty C", grid=True) == Command("pick", 15, part="C")  # no 50 is on screen
    assert command("click 7 bottom right corner", grid=True).part == "D"
    for said in ("a", "for a", "to a", "53 e", "play a", "click a", "53 a b", "top left"):
        assert command(said, grid=True) is None, said
    # As the speech model on the user's PC wrote them (25 Dec 2026).
    for heard, n, part in (
        ("Fifty three eight.", 53, "A"), ("53 p", 53, "B"), ("53 v", 53, "B"), ("53 sea", 53, "C"), ("53 day", 53, "A"),
        ("a teen A", 18, "A"), ("A team B.", 18, "B"), ("A D six B", 86, "B"), ("AT6D", 86, "D"), ("A6B", 86, "B"),
        ("A V6B", 86, "B"), ("53 toplet", 53, "A"), ("53 bottom net", 53, "C"),
    ):  # fmt: skip
        assert command(heard, grid=True) == Command("pick", n, part=part), heard
    for heard in ("Clifty three A.", "clip 53 A", "flick 53A", "click fifty three eight"):
        cmd = command(heard, grid=True)
        assert cmd == Command("pick", 53, part="A") and cmd.clicks, heard
    assert command("click a teen C", grid=True) == Command("pick", 18, part="C")
    # Heard for two letters: never a click, and mostly nothing at all.
    for heard in (
        "click 53 day",
        "53 e",
        "53 feet",
        "8060",
        "eighty sixty",
        "a teeny",
        "click a t",
        "a d",
        "clifty th",
    ):
        assert command(heard, grid=True) is None, heard
    assert command("eighty eight", grid=True) == Command("pick", 88)
    assert command("click ninety eight", grid=True) == Command("pick", 98)
    assert line("grid 53B") == line("grid 53 b") == Command("pick", 53, part="B") and not line("grid 53B").clicks
    assert line("click number 53B") == Command("pick", 53, part="B") and line("click number 53B").clicks
    assert line("click number 53").part == ""


@pytest.mark.parametrize(
    "said, verb",
    [
        ("Click here.", "click"), ("Double click here", "double"), ("right-click here please", "rightclick"),
        ("click where the cursor is", "click"), ("left click at the mouse pointer", "click"), ("press here", "click"),
        ('click @"here"', "click"), ("Clier.", "click"), ("Click hear", "click"),
    ],
)  # fmt: skip
def test_click_here_is_understood(said, verb):
    assert click(said) == Click(verb)
    assert click(Click(verb).line) == Click(verb)


def test_click_alone_needs_a_mouse_that_was_just_moved():
    for said in ("Click.", "click it", "click there", "double click", "right click"):
        assert click(said) is None and click(said, moved=True) is not None, said
    for said in ("click subscribe", "click 12", "press", "press enter", "right here", "click the first one"):
        assert click(said, moved=True) is None, said


# --------------------------------------------------------------- the squares
def test_two_numbers_reach_any_spot():
    for size in ((1920, 1080), (1280, 720), (1366, 768), (1280, 800), (1080, 1920), (3440, 1440)):
        g = grid.whole(size)
        shown = numbers.labels(len(g.cells), numbers.NOT_LETTERED)
        assert 70 <= len(shown) and shown[-1] < 100, size  # none has three digits
        for x, y in ((1, 1), (size[0] - 1, size[1] - 1), (size[0] * 0.31, size[1] * 0.77), (size[0] / 2, size[1] / 2)):
            at = lambda c: c[0] <= x <= c[0] + c[2] and c[1] <= y <= c[1] + c[3]  # noqa: E731, B023
            fine = g.open(next(c for c in g.cells if at(c)))
            assert len(numbers.labels(len(fine.cells))) == 81 and fine.outer is g
            l, t, w, h = next(c for c in fine.cells if at(c))
            off = max(abs(l + w / 2 - x), abs(t + h / 2 - y)) * 1920 / max(size[0], 1920)
            assert off <= 11, (size, x, y, off)
            assert l >= 0 and t >= 0 and l + w <= size[0] + 0.01 and t + h <= size[1] + 0.01


def ear(agent, s):
    """The user, heard on this computer."""
    agent.ear = SimpleNamespace(started_t=s.clock.now(), starts=1)

    async def hears(text):
        await asyncio.sleep(0.02)  # the clock's own step
        agent.ear.started_t = s.clock.now()
        agent.ear.starts += 1
        await agent._heard_here(text, agent.ear.started_t)

    return hears


def picture(s):
    """What `ink.draw` puts on screen, whole."""
    drawn, emit = [], s.emit

    async def watched(kind, **data):
        if kind == "ink.draw":
            drawn.append(data["params"])
        await emit(kind, **data)

    s.emit = watched
    return drawn


def test_show_grid_then_two_numbers_then_click(monkeypatch):
    async def check(s, agent):
        at, near = screen(monkeypatch, s)
        drawn, hears = picture(s), ear(agent, s)
        w, h = s.ring.newest().width, s.ring.newest().height
        await hears("Show grid.")
        assert drawn[-1]["grid"] is True and "zoom" not in drawn[-1] and drawn[-1]["marks"][0][:3] == [1, 0, 0]
        first = {m[0]: m[1:] for m in drawn[-1]["marks"]}
        assert (await agent.tool_act(["show grid"]))["note"] == EAR_DID
        await hears("Fifty.")  # 15: no "fifty" is on screen
        assert drawn[-1]["zoom"][0] < first[15][0] and len(drawn[-1]["marks"]) == 81 and not s.ran
        x, y, cw, ch = {m[0]: m[1:] for m in drawn[-1]["marks"]}[12]
        await hears("twelve")
        assert s.ran == [f"move {int(x + cw / 2)} {int(y + ch / 2)}"]
        assert near((x + cw / 2) * 1920 / w, (y + ch / 2) * 1080 / h) and drawn[-1] == {"marks": []}, at
        assert agent.board is None
        # From there: small steps, and "click" alone is enough.
        await hears("a little left")
        assert near((x + cw / 2) * 1920 / w - 8, (y + ch / 2) * 1080 / h), at
        await hears("Click.")
        assert s.ran[-1].startswith("click ") and len(s.ran) == 3 and not s.told
        assert (await agent.tool_act(["click here"]))["note"] == EAR_DID and len(s.ran) == 3

    live(check)


def test_a_lettered_part_is_reached_in_one_command(monkeypatch):
    async def check(s, agent):
        at, near = screen(monkeypatch, s)
        drawn, hears = picture(s), ear(agent, s)
        w, h = s.ring.newest().width, s.ring.newest().height
        await hears("Show grid.")
        assert drawn[-1]["parts"] is True
        x, y, cw, ch = {m[0]: m[1:] for m in drawn[-1]["marks"]}[53]
        await hears("53B")
        assert s.ran == [f"move {int(x + cw * 0.75)} {int(y + ch * 0.25)}"] and agent.board is None
        assert near((x + cw * 0.75) * 1920 / w, (y + ch * 0.25) * 1080 / h), at
        # The model heard it too, and is late.
        assert (await agent.tool_act(["grid 53B"]))["ok"] and len(s.ran) == 1
        await hears("Click.")
        assert s.ran[-1].startswith("click ") and len(s.ran) == 2
        await hears("Show grid.")
        await hears("click 12 C")
        assert s.ran[-1].startswith("click ") and len(s.ran) == 3 and agent.board is None and not s.told
        # A number alone still opens its square, which has no letters.
        await hears("Show grid.")
        await hears("53")
        assert agent.board.grid.outer and "parts" not in drawn[-1]
        await hears("12 A")
        assert "no letters" in s.told[-1] and len(s.ran) == 3

    live(check)


def test_the_model_reaches_a_part_too_but_clicks_only_when_asked(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        s.live_act = act = moves_or_clicks(s)
        says(agent, "Show me a grid")
        await agent.tool_act(["show grid"])
        assert not (await agent.tool_act(["grid 53B"]))["ok"] and not act.ran  # nobody said one yet
        says(agent, "fifty-three B")
        assert (await agent.tool_act(["click number 53B"]))["ok"] and act.ran[-1].startswith("move ")
        says(agent, "Show numbers")
        await agent.tool_act(["show numbers"])
        says(agent, "one B")
        out = await agent.tool_act(["click number 1B"])
        assert not out["ok"] and "only the squares of a grid" in out["error"] and len(act.ran) == 1

    live(check)


def test_click_and_a_number_opens_a_square_and_clicks_in_it(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        s.live_act = act = moves_or_clicks(s)
        hears = ear(agent, s)
        await hears("Show grid.")
        await hears("click 47")
        assert agent.board.grid.outer and not act.ran  # it only opens
        await hears("back")
        assert agent.board.grid.outer is None
        await hears("click 18")
        await hears("right click 9")
        assert [r.split()[0] for r in act.ran] == ["rightclick"] and agent.board is None
        await hears("show grid")
        await hears("back")  # the first grid: it goes
        assert agent.board is None and not s.told

    live(check)


def moves_or_clicks(s):
    async def act(lines, **kw):
        act.ran.append(lines[-1])
        return [f"{lines[-1]} (ok)"]

    act.ran = []
    return act


def test_the_models_late_call_for_a_square_does_nothing(monkeypatch):
    """The model hears the numbers too. Its call for the first one can come
    when the next grid is up and the user is speaking again."""

    async def check(s, agent):
        screen(monkeypatch, s)
        hears = ear(agent, s)
        await hears("Show grid.")
        await hears("twelve")
        fine = agent.board
        agent.ear.started_t, agent.ear.starts = s.clock.now() + 0.01, agent.ear.starts + 1
        out = await agent.tool_act(["click number 12"])
        assert out["ok"] and "done already" in out["done"][0] and agent.board is fine and not s.ran
        # The next number, understood by the model alone, is done.
        says(agent, "seven")
        assert (await agent.tool_act(["grid 7"]))["ok"] and agent.board is None and s.ran[-1].startswith("move ")

    live(check)


def test_the_model_can_do_all_of_it(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        s.live_act = act = moves_or_clicks(s)
        says(agent, "Show me a grid")
        assert "squares are on screen" in (await agent.tool_act(["show grid"]))["done"][0]
        out = await agent.tool_act(["grid 3"])  # nobody said a number yet
        assert not out["ok"] and "say that number themselves" in out["error"]
        assert "did not ask" in (await agent.tool_act(["hide grid"]))["done"][0] and agent.board.grid
        says(agent, "forty-seven")
        assert (await agent.tool_act(["click number 47"]))["ok"] and agent.board.grid.outer
        says(agent, "twelve")  # "click" is the model's word, not the user's
        assert (await agent.tool_act(["click number 12"]))["ok"] and act.ran[-1].startswith("move ")
        says(agent, "Click here")
        assert (await agent.tool_act(["click here"]))["ok"] and act.ran[-1].startswith("click ")
        assert (await agent.tool_act(["click here"]))["repeat"] is True and len(act.ran) == 2
        # Understood here only after the model did it.
        await agent._heard_here("Click here.", s.clock.now() - 1)
        assert len(act.ran) == 2

    live(check)


def test_a_grid_stays_while_the_page_moves(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        hears = ear(agent, s)
        await hears("show grid")
        s.ring.changes += 5
        await asyncio.sleep(0.7)
        assert agent.board and agent.board.grid
        await hears("show numbers")
        assert agent.board.everything and agent.board.grid is None
        await hears("show grid")
        await hears("cancel")
        assert agent.board is None

    live(check)


def test_never_ask_does_not_click_delete_by_a_number_heard_wrong(monkeypatch):
    async def check(s, agent):
        at, _ = screen(monkeypatch, s)
        s.live_act = act = moves_or_clicks(s)
        frame = s.ring.newest()
        s.rows[:] = [
            el("button", "Delete repository", 0, 0, frame.width, frame.height),
            el("button", "Star", 5, 5, 9, 9),
        ]
        hears = ear(agent, s)
        await hears("click here")
        assert not act.ran and "Delete repository" in s.told[-1] and agent.board.confirm and len(s.told) == 1
        await hears("cancel")
        for said in ("show grid", "one", "click nine"):
            await hears(said)
        assert not act.ran and len(s.told) == 2
        await hears("one")
        assert len(act.ran) == 1 and act.ran[0].startswith("click ")
        # The smallest control there is the one that is clicked.
        at[:] = [round(9 * 1920 / frame.width), round(9 * 1080 / frame.height)]
        await hears("click here")
        assert len(act.ran) == 2 and len(s.told) == 2

    live(check, FILES, mode="never_ask")


def test_what_cannot_be_is_said(monkeypatch):
    async def check(s, agent):
        at, _ = screen(monkeypatch, s)
        hears = ear(agent, s)
        await hears("show grid")
        await hears("click here")
        assert "Say a number of the grid first" in s.told[-1]
        await hears("ninety nine")
        assert "No square has the number 99" in s.told[-1]
        agent.board.grid = grid.whole((640, 480))
        await hears("seven")
        assert "The screen changed" in s.told[-1] and agent.board is None
        at[:] = [-500, 20]  # on another screen
        await hears("click here")
        assert "The mouse is not on the screen" in s.told[-1]
        monkeypatch.setattr(shot, "cursor", lambda: None)
        await hears("show grid")
        assert "whole screen" in s.told[-1] and agent.board is None and not s.ran

    live(check)


def test_small_steps_only_right_after_a_grid():
    assert cursor.command("left", PICKED).fine and not cursor.command("move cursor left", PICKED).fine
    assert cursor.command("back", PICKED) is cursor.command("too far", PICKED) is None
    left = cursor.command("left", PICKED)
    assert cursor.command("a bit more", left).fine
    assert (cursor.length(left, 1920), cursor.length(cursor.Ask(-1, 0), 1920)) == (40, 240)
