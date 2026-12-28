""" "Click 53A": the control in that part of the screen, or a question."""

from __future__ import annotations

import asyncio

import pytest
from test_live_clicks import el
from test_live_cursor import screen
from test_live_grid import ear, moves_or_clicks
from test_live_numbers import live, says

from glider.live import grid, snap
from glider.live.numbers import Command, command, line

PART = (400.0, 300.0, 80.0, 80.0)  # its middle is 440, 340
FRAME = (1920, 1080)


def meant(*rows):
    return [r["title"] for r in snap.meant(list(rows), PART, FRAME)]


def button(name, x, y, w, h, role="button"):
    return el(role, name, x, y, w, h)


# ------------------------------------------------------------- which control
def test_the_button_in_a_part_is_meant_wherever_in_it_it_is():
    small = button("Close", 404, 304, 16, 16)
    assert meant(small) == ["Close"] and snap.point(small, PART, [small]) == (412, 312)
    assert meant(small, button("Next door", 300, 300, 90, 30)) == ["Close"]
    assert meant() == [] == meant(button("Elsewhere", 900, 300, 40, 40))


def test_a_button_on_an_edge_counts_for_the_part_with_most_of_it():
    mostly_here = button("Save", 380, 320, 80, 30)  # 60 of its 80 pixels
    mostly_there = button("Save", 340, 320, 80, 30)
    halves = button("Save", 360, 320, 80, 30)
    corner = button("Save", 390, 290, 20, 20)
    # A piece of it here, and another control: both are offered.
    third = button("Save", 350, 320, 80, 30)
    assert meant(third, button("Undo", 440, 340, 30, 30)) == ["Save", "Undo"]
    assert meant(mostly_here) == ["Save"] == meant(halves) == meant(corner)
    # The smaller piece is enough only where nothing else is.
    assert meant(mostly_there) == ["Save"]
    assert meant(mostly_there, button("Undo", 440, 340, 30, 30)) == ["Undo"]
    assert meant(button("Save", 325, 320, 80, 30)) == []  # 5 of its 80


def test_what_two_buttons_share_is_asked():
    pair = button("Like", 405, 320, 30, 30), button("Share", 445, 320, 30, 30)
    assert meant(*pair) == ["Like", "Share"]
    # Also a tiny one beside or on a big one: a tab's close button (26 Dec 2026).
    assert meant(button("Tab", 405, 320, 70, 40), button("Close", 460, 330, 10, 10)) == ["Tab", "Close"]
    cells = button("1,204", 402, 310, 70, 20, "cell"), button("", 402, 340, 70, 20, "cell")
    assert meant(*cells, button("Reply", 420, 362, 30, 15)) == ["Reply"] and len(meant(*cells)) == 2


def test_a_tile_with_a_button_on_it_is_asked_and_a_page_is_not():
    tile = button("Video", 300, 250, 360, 200, "link")
    more = button("More", 455, 350, 20, 20)
    assert meant(tile) == ["Video"] and snap.point(tile, PART, [tile]) == (440, 340)
    assert meant(tile, more) == ["More", "Video"]
    page = button("Document", 100, 100, 1700, 900, "field")
    assert meant(page, more) == ["More"] and meant(page) == ["Document"]
    # Not under the letter: the tile is only behind the button's corner.
    assert meant(button("Video", 300, 345, 360, 200, "link"), more) == ["More"]


def test_a_wide_control_is_clicked_in_the_part_that_was_named():
    row = button("Search", 200, 330, 900, 30, "field")
    assert meant(row) == ["Search"] and snap.point(row, PART, [row]) == (440, 345)
    volume = button("Volume", 420, 330, 50, 10, "slider")
    assert snap.point(volume, PART, [volume])[0] == 445


# ------------------------------------------------------------ the nine points
def test_the_points_of_a_part_are_a_third_of_it_apart():
    assert grid.spot(PART) == grid.spot(PART, "middle") == (440, 340)
    assert grid.spot(PART, "top left") == (413, 313) and grid.spot(PART, "bottom") == (440, 366)
    assert [grid.quarter((0, 0, 160, 160), i)[:2] for i in range(4)] == [(0, 0), (80, 0), (0, 80), (80, 80)]


@pytest.mark.parametrize(
    "said, spot",
    [
        ("65A top left", "top left"), ("65 a, top left.", "top left"), ("sixty five A bottom right", "bottom right"),
        ("65A at the top", "top"), ("65 A in the middle", "middle"), ("65A center", "middle"), ("65A left side", "left"),
        ("65A top left corner", "top left"), ("65 eight toplet", "top left"), ("65 top left bottom", "bottom"),
    ],
)  # fmt: skip
def test_a_point_is_named_after_the_part(said, spot):
    want = Command("pick", 65, part="A", spot=spot)
    assert command(said, grid=True) == want and not command(said, grid=True).clicks
    clicked = command(f"click {said}", grid=True)
    assert clicked == want and clicked.clicks
    assert command(said) is None  # no grid, no parts


def test_other_words_after_a_part_are_not_a_point():
    for said in ("65A please open it", "65 top", "65A up", "65 left", "65A top left of the page"):
        assert command(said, grid=True) is None, said
    assert command("65 top left", grid=True) == Command("pick", 65, part="A")
    assert command("a teen B top right", grid=True) == Command("pick", 18, part="B", spot="top right")
    assert line("grid 65A top left") == Command("pick", 65, part="A", spot="top left")
    assert line("click number 65B the middle").spot == "middle" and line("click number 65B middle").clicks
    assert line("grid 65A somewhere") is None and line("grid 65 top left") is None


# ------------------------------------------------------------ on the screen
def part_of(agent, n, letter):
    cell = tuple(agent.board.marks[n].found.element.values())
    return grid.quarter(cell, "ABCD".index(letter))


def at(row):
    return f"{row['x'] + row['w'] // 2} {row['y'] + row['h'] // 2}"


def test_click_a_part_goes_to_its_button_and_a_named_point_does_not(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        s.live_act = act = moves_or_clicks(s)
        hears = ear(agent, s)
        await hears("show grid")
        x, y, w, h = part_of(agent, 53, "B")
        s.rows[:] = [el("button", "Reply", int(x) + 2, int(y) + 2, int(w / 4), int(h / 4))]
        await hears("click 53B")
        assert act.ran == [f"click {at(s.rows[0])}"] and agent.board is None
        await hears("show grid")
        await hears("53B")  # pointing goes where the click would
        assert act.ran[-1] == f"move {at(s.rows[0])}"
        await hears("show grid")
        await hears("click 53B bottom right")
        px, py = grid.spot((x, y, w, h), "bottom right")
        assert act.ran[-1] == f"click {px} {py}" and len(act.ran) == 3
        s.rows.clear()  # an app that names nothing: the middle, as before
        await hears("show grid")
        await hears("click 53B")
        assert act.ran[-1] == f"click {int(x + w / 2)} {int(y + h / 2)}" and not s.told

    live(check)


def test_two_buttons_in_a_part_are_numbered_and_one_is_clicked(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        s.live_act = act = moves_or_clicks(s)
        hears = ear(agent, s)
        await hears("show grid")
        x, y, w, h = part_of(agent, 53, "A")
        s.rows[:] = [
            el("button", name, int(x + dx * w), int(y + h / 3), int(w / 4), int(h / 4))
            for name, dx in (("Like", 0.1), ("Share", 0.6))
        ]
        await hears("right click 53A")
        assert not act.ran and len(agent.board.marks) == 2 and "2 things are there" in s.told[-1].lower()
        # The model heard the same, and must not choose.
        await agent.tool_act(["click number 53A"])
        await agent.tool_act(["click number 1"])
        assert not act.ran and len(agent.board.marks) == 2
        await hears("two")
        assert act.ran == [f"rightclick {at(s.rows[1])}"] and agent.board is None
        # Only pointing: the middle, and no question.
        await hears("show grid")
        await hears("53A")
        assert act.ran[-1] == f"move {int(x + w / 2)} {int(y + h / 2)}" and len(s.told) == 1

    live(check)


def test_the_user_picks_through_the_model_when_nothing_is_heard_here(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        s.live_act = act = moves_or_clicks(s)
        says(agent, "Show me a grid")
        await agent.tool_act(["show grid"])
        x, y, w, h = part_of(agent, 1, "A")
        s.rows[:] = [el("button", n, int(x + dx * w), int(y + 9), 9, 9) for n, dx in (("Like", 0.1), ("Share", 0.6))]
        says(agent, "click one A")
        assert "things are there" in (await agent.tool_act(["click number 1A"]))["error"]
        says(agent, "one")  # the same number as the square, at once
        assert (await agent.tool_act(["click number 1"]))["ok"] and act.ran == [f"click {at(s.rows[0])}"]

    live(check)


def test_never_ask_still_asks_before_a_delete_it_snapped_to(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        s.live_act = act = moves_or_clicks(s)
        hears = ear(agent, s)
        await hears("show grid")
        x, y, w, h = part_of(agent, 53, "A")
        s.rows[:] = [el("button", "Delete repository", int(x) + 2, int(y) + 2, int(w / 4), int(h / 4))]
        await hears("click 53A")
        assert not act.ran and agent.board.confirm and "Delete repository" in s.told[-1]
        await hears("one")
        assert act.ran == [f"click {at(s.rows[0])}"]

    live(check, mode="never_ask")


def test_pointing_does_not_wait_for_a_slow_app(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        hears = ear(agent, s)
        await hears("show grid")
        x, y, w, h = part_of(agent, 53, "A")

        async def slow():
            await asyncio.sleep(5)

        s.clickable = slow
        await asyncio.wait_for(hears("53A"), 2)
        assert s.ran == [f"move {int(x + w / 2)} {int(y + h / 2)}"]

    live(check)
