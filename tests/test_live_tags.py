"""Numbers that stay on screen while Live runs (live/tags.py)."""

from __future__ import annotations

import asyncio
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw
from test_live_clicks import NEWS, el
from test_live_numbers import live, says

from glider.live.agent import KEPT, NOT_KEPT
from glider.live.numbers import Command, command, line
from glider.live.numbers import says as has
from glider.live.tags import ASIDE_FROM, renumber
from glider.types import Frame


# ------------------------------------------------------------------ words
@pytest.mark.parametrize(
    "said",
    [
        "Always show numbers.", "always show the numbers", "keep the numbers on the screen", "keep numbers on",
        "Always keep the numbers on the screen", "keep showing numbers", "numbers always on", "keep numbers visible",
        "show numbers all the time", "please keep the numbers on screen",
    ],
)  # fmt: skip
def test_ways_to_ask_for_numbers_that_stay(said):
    assert command(said) == command(said, shown=False) == command(said, always=True) == Command("keep")


def test_ways_to_turn_them_off():
    for said in ("hide numbers", "Hide the numbers.", "stop showing numbers", "don't show numbers", "high numbers"):
        cmd = command(said, always=True)
        assert cmd == Command("hide") and not cmd.drop, said
    assert command("hide grid", always=True).drop and command("cancel").drop
    for said in ("no", "cancel", "never mind", "keep scrolling", "keep the number of posts", "always"):
        assert command(said, always=True) is None, said
    assert line("always show numbers") == Command("keep")


def test_only_a_click_is_about_numbers_that_are_always_there():
    for said, n in (
        ("click 115", 115),
        ("Click one fifteen.", 115),
        ("tap 12", 12),
        ("number seven", 7),
        ("Take one fifty six.", 156),
        ("take one hundred fifteen", 115),
    ):
        assert command(said, always=True) == Command("pick", n), said
    assert command("double click 3", always=True).verb == "double"
    for said in (
        "seven",
        "115",
        "press 5",
        "say five",
        "to",
        "click free",
        "flick won",
        "take five",
        "take two",
        "take a break",
        "it takes fifty six",
    ):
        assert command(said, always=True) is None, said
    assert has("could you click one fifteen for me", 115) and has("click 150", 115) and has("the twelfth, 12", 12)
    assert not has("click the reply button", 1) and not has("click 11", 1)


# ------------------------------------------------------------------ which control has which
def page(top: int, count: int = 6, first: int = 0):
    """A feed scrolled by `top`: each post has a title, and a Like like all others."""
    rows = [el("link", "Home", 10, 10), el("button", "Search", 200, 10)]
    for i in range(first, first + count):
        y = 100 + i * 120 - top
        if 60 <= y < 700:
            rows += [el("link", f"Post {i}", 100, y), el("button", "Like", 100, y + 40)]
    return rows


def numbered(marks):
    """What each number is on: a post's Like by the post it is under."""
    out, post = {}, ""
    for n, m in marks.items():
        name = m.found.element["title"]
        post = name if name.startswith("Post") else post
        out[name if name != "Like" else f"Like {post}"] = n
    return out


@pytest.mark.parametrize("by", [30, 90, 120, 240])
def test_a_control_keeps_its_number_when_the_page_scrolls(by):
    was = renumber({}, page(0, 8), 1.0)
    now = renumber(was, page(by, 8), 2.0)
    before, after = numbered(was), numbered(now)
    assert list(was) == list(range(1, len(was) + 1))
    stayed = before.keys() & after.keys()
    assert len(stayed) >= 8 and all(before[k] == after[k] for k in stayed)
    new = {after[k] for k in after.keys() - before.keys()}
    assert not new & set(was) and len(now) == len(page(by, 8))
    assert all(m.at == (2.0 if n in new else 1.0) for n, m in now.items())


def test_another_page_starts_from_one():
    was = renumber({}, page(0), 1.0)
    now = renumber(was, [el("link", f"Chapter {i}", 50, 100 + 30 * i) for i in range(9)], 2.0, retired=range(1, 9))
    assert list(now) == list(range(1, 10)) and all(m.at == 2.0 for m in now.values())
    crowd = [el("button", f"Item {i}", 10 + i % 20 * 50, 10 + i // 20 * 40, 40) for i in range(300)]
    was = renumber({}, crowd, 1.0)
    now = renumber(
        was,
        [
            dict(r, title=r["title"] + ("" if i % 2 else " more"), x=r["x"] + 4 * (i % 2 == 0))
            for i, r in enumerate(crowd)
        ],
        2.0,
    )
    assert len(now) == 300 and max(now) <= 400


def test_only_new_controls_get_new_numbers_and_a_used_one_waits():
    rows = [el("button", name, 10, 10 + 40 * i) for i, name in enumerate(("Reply", "Edit", "Share"))]
    was = renumber({}, rows, 1.0)
    now = renumber(was, [rows[0], el("button", "Report", 300, 10), rows[2]], 2.0, retired=[2])
    assert {n: m.found.element["title"] for n, m in now.items()} == {1: "Reply", 4: "Report", 3: "Share"}
    # The same button with another name keeps its number.
    now = renumber(was, [rows[0], dict(rows[1], title="Editing"), rows[2]], 2.0)
    assert now[2].found.element["title"] == "Editing" and now[2].at == 1.0


def test_a_button_named_with_a_number_has_that_number():
    keys = [el("button", name, 10, 10 + 40 * i) for i, name in enumerate(("Clear", "7", "8", "1", "2", "Equals"))]
    marks = renumber({}, keys, 1.0)
    assert {m.found.element["title"]: n for n, m in marks.items()} == {
        "Clear": 3, "7": 7, "8": 8, "1": 1, "2": 2, "Equals": 4,
    }  # fmt: skip
    # Also when that number was on something else.
    marks = renumber(renumber({}, keys[:1], 1.0), [keys[0], keys[3]], 2.0)
    assert marks[1].found.element["title"] == "1" and marks[2].found.element["title"] == "Clear"


PAGE = [0, 86, 1280, 714]
BAR = [
    el("tab", "Home / X", 40, 5, 200, 30),
    el("button", "Reload", 60, 45, 24, 24),
    el("field", "Address and search bar", 150, 45, 600, 28),
]


def shown(marks):
    return {m.found.element["title"]: m.n for m in marks.values() if not m.aside}


def test_a_browsers_own_bar_shows_no_numbers_and_the_page_has_the_short_ones():
    marks = renumber({}, [*BAR, *page(0)], 1.0, page=PAGE)
    hidden = {m.found.element["title"]: m.n for m in marks.values() if m.aside}
    # page() has two controls in the bar's place too.
    assert hidden.keys() == {"Home / X", "Reload", "Address and search bar", "Home", "Search"}
    assert sorted(m.n for m in marks.values() if not m.aside) == list(range(1, len(page(0)) - 1))
    assert min(hidden.values()) > ASIDE_FROM
    # They keep them, and "show numbers" shows them.
    again = renumber(marks, [*BAR, *page(30)], 2.0, page=PAGE)
    assert hidden.items() <= {m.found.element["title"]: m.n for m in again.values() if m.aside}.items()


def test_an_app_that_is_no_browser_shows_all_its_numbers():
    ribbon = [el("button", "Bold", 60, 45, 24, 24), el("field", "Email address", 150, 45, 600, 28)]
    assert not any(m.aside for m in renumber({}, [*ribbon, *page(0)], 1.0, page=PAGE).values())
    assert not any(m.aside for m in renumber({}, [*BAR, *page(0)], 1.0).values())


def test_a_person_in_a_post_has_one_number():
    post = [
        el("link", "", 100, 200, 40, 40),
        el("link", "Ann Lee", 148, 200, 60, 20),
        el("link", "@annlee", 212, 200, 60, 20),
        el("link", "2h", 290, 200, 20, 20),
        el("link", "@bob", 148, 240, 40, 20),  # in the post's text
    ]
    marks = renumber({}, post, 1.0)
    assert [m.found.element["title"] for m in marks.values() if not m.aside] == ["", "2h", "@bob"]
    # No picture: the name has it. Also with the handle below the name.
    marks = renumber({}, post[1:3], 1.0)
    assert list(shown(marks)) == ["Ann Lee"]
    below = [el("link", "Ann Lee", 900, 300, 60, 20), el("link", "@annlee", 900, 320, 60, 20)]
    assert list(shown(renumber({}, below, 1.0))) == ["Ann Lee"]


def test_one_that_comes_out_of_hiding_gets_a_new_number():
    handle = el("link", "@annlee", 212, 200, 60, 20)
    was = renumber({}, [el("link", "Ann Lee", 148, 200, 60, 20), handle], 1.0)
    now = renumber(was, [handle], 2.0)
    assert [(m.n <= ASIDE_FROM, m.at) for m in now.values()] == [(True, 2.0)]


# ------------------------------------------------------------------ on screen
def shot(top: int = 0) -> bytes:
    im = Image.new("RGB", (1280, 800), "white")
    draw = ImageDraw.Draw(im)
    for y in range(-top, 800, 90):
        draw.rectangle((100, y, 700, y + 45), fill="black")
    out = BytesIO()
    im.save(out, "JPEG")
    return out.getvalue()


def staying(check, rows=NEWS, on=True, **kw):
    """Live with the setting on, and the client's numbers in `s.drawn`."""

    async def run(s, agent):
        s.reads, s.sent = 0, []
        clickable, emit = s.clickable, s.emit

        async def counted():
            s.reads += 1
            return await clickable()

        async def watched(kind, **data):
            s.sent.append((kind, data))
            await emit(kind, **data)

        s.clickable, s.emit = counted, watched
        s.changed = lambda jpeg=b"": s.ring.push(Frame(jpeg or shot(), 1280, 800, s.clock.now(), changed=True))
        if on:
            s.keep_numbers = True
            agent.tags.start()
            await asyncio.sleep(0.25)
        await check(s, agent)

    live(run, rows, **kw)


def test_numbers_are_there_without_asking_and_one_is_clicked():
    async def check(s, agent):
        assert [m[0] for m in s.drawn[-1]] == [1, 2, 3, 4] and agent.board is None
        assert [d for k, d in s.sent if k == "ink.draw"][-1]["params"]["quiet"] is True
        await agent._heard_here("three", s.clock.now())
        assert not s.ran  # a number alone may be about anything
        await agent._heard_here("Click three.", s.clock.now())
        assert s.ran == ["click 350 315"]
        assert s.drawn[-1] and agent.tags.shown  # and they stay
        await agent._heard_here("cancel", s.clock.now())
        assert agent.tags.on

    staying(check)


def test_they_are_read_again_only_when_the_screen_changes():
    async def check(s, agent):
        reads = s.reads
        await asyncio.sleep(0.9)
        assert s.reads == reads == 1
        s.rows.append(el("button", "New one", 900, 700))
        s.changed()
        await asyncio.sleep(0.4)
        assert s.reads == 2 and [m[0] for m in s.drawn[-1]] == [1, 2, 3, 4, 5]

    staying(check)


def test_a_video_does_not_have_them_read_all_the_time():
    async def check(s, agent):
        s.changed(shot())
        await asyncio.sleep(0.8)
        s.reads = 0
        agent.tags._gap = 3.0  # as after a few reads that found nothing new
        agent.tags._next = s.clock.now() + 3.0
        for i in range(5):
            s.changed(shot() + bytes([i]))  # changed, but not where the numbers are
            await asyncio.sleep(0.15)
        assert s.reads == 0
        s.changed(shot(45))  # a scroll
        await asyncio.sleep(0.3)
        assert s.reads == 1

    staying(check)


def test_nothing_changes_while_the_user_speaks():
    async def check(s, agent):
        agent.ear = SimpleNamespace(started_t=s.clock.now(), starts=1, vad=SimpleNamespace(utterance_s=0.4))
        s.rows.insert(0, el("button", "New one", 900, 700))
        s.changed()
        await asyncio.sleep(0.9)
        assert s.reads == 1
        agent.ear.vad.utterance_s = 0
        await asyncio.sleep(0.3)
        assert s.reads == 2
        agent.ear = None

    staying(check)


def test_a_number_that_came_up_after_the_words_or_changed_hands_is_not_clicked():
    async def check(s, agent):
        t = s.clock.now()
        await asyncio.sleep(0.05)
        s.rows.append(el("button", "New one", 900, 700))
        s.changed()
        await asyncio.sleep(0.9)
        await agent._heard_here("click 5", t)
        assert not s.ran and "No control has the number 5" in s.told[-1]
        await agent._heard_here("click 5", s.clock.now())
        assert len(s.ran) == 1
        s.rows[2] = dict(s.rows[2], title="Delete everything")
        await agent._heard_here("click 2", s.clock.now())
        assert len(s.ran) == 1 and "no longer where" in s.told[-1]

    staying(check)


def test_a_second_click_said_before_the_first_was_done_is_done_too():
    async def check(s, agent):
        t = s.clock.now()
        await agent._heard_here("click two", t)
        await agent._heard_here("click three", t)
        assert len(s.ran) == 2
        # But not the one the model has done for the same words.
        says(agent, "click three")
        await agent.tool_act(["click number 3"])
        await agent._heard_here("click three", t)
        assert len(s.ran) == 3

    staying(check)


def test_the_client_is_told_which_links_may_begin_in_the_middle_of_a_line():
    async def check(s, agent):
        params = [d["params"] for kind, d in s.sent if kind == "ink.draw"][-1]
        assert params["marks"] == [[1, 100, 120, 600, 40], [2, 100, 200, 90, 18]]
        assert params["wraps"] == [1] and params["quiet"]

    staying(
        check,
        [el("link", "Planting trees in dry places", 100, 120, 600, 40), el("link", "Terms of use", 100, 200, 90, 18)],
    )


def test_a_number_that_does_not_show_is_not_clicked_until_it_does():
    async def check(s, agent):
        s.page = PAGE
        agent.tags.start()
        await asyncio.sleep(0.25)
        assert [m[0] for m in s.drawn[-1]] == [1, 2, 3, 4]
        hidden = max(agent.tags.marks)
        await agent._heard_here(f"click {hidden}", s.clock.now())
        assert not s.ran
        await agent._heard_here("show numbers", s.clock.now())
        assert hidden in [m[0] for m in s.drawn[-1]]
        await agent._heard_here(f"click {hidden}", s.clock.now())
        assert len(s.ran) == 1

    staying(check, [*BAR, *(dict(r, y=r["y"] + 100) for r in NEWS)], on=False)


def test_a_click_is_not_lost_after_a_wrong_early_guess():
    async def check(s, agent):
        t = s.clock.now()
        assert await agent.early.heard("show numbers", t) and agent.board is not None
        assert not await agent.early.went_on("click two", t)
        assert agent.board is None and agent.tags.shown and [m[0] for m in s.drawn[-1]] == [1, 2, 3, 4]
        await agent._heard_here("click two", t)
        assert s.ran == ["click 350 215"]

    staying(check)


def test_the_model_clicks_only_a_number_the_user_said():
    async def check(s, agent):
        says(agent, "open the second story")
        out = await agent.tool_act(["click number 2"])
        assert not out["ok"] and "must say that number" in out["error"] and not s.ran
        says(agent, "click two")
        assert (await agent.tool_act(["click number 2"]))["ok"] and len(s.ran) == 1

    staying(check)


def test_never_ask_still_asks_before_send_and_the_numbers_come_back():
    async def check(s, agent):
        await agent._heard_here("click five", s.clock.now())
        assert not s.ran and agent.board.confirm and [m[0] for m in s.drawn[-1]] == [1]
        await agent._heard_here("cancel", s.clock.now())
        await asyncio.sleep(0.9)
        assert agent.tags.on and len(s.drawn[-1]) == 5 and not s.ran

    staying(check, [*NEWS, el("button", "Send", 900, 700)], mode="never_ask")


def test_show_numbers_makes_the_same_ones_easy_to_read():
    async def check(s, agent):
        del s.rows[1]
        await agent._heard_here("show numbers", s.clock.now())
        assert agent.board.everything and [m[0] for m in s.drawn[-1]] == [2, 3, 4]
        await agent._heard_here("three", s.clock.now())
        assert s.ran == ["click 350 315"]

    staying(check)


def test_they_are_turned_on_and_off_by_voice_and_the_app_is_told():
    async def check(s, agent):
        settings = lambda: [d["keep_numbers"] for k, d in s.sent if k == "settings.changed"]  # noqa: E731
        await agent._heard_here("Always show numbers.", s.clock.now())
        assert agent.tags.on and s.keep_numbers and settings() == [True] and s.told == [KEPT]
        await asyncio.sleep(0.3)
        assert len(s.drawn[-1]) == 4
        await agent._heard_here("Hide numbers.", s.clock.now())
        assert not agent.tags.on and not s.keep_numbers and settings() == [True, False] and s.told[-1] == NOT_KEPT
        assert s.drawn[-1] == [] and not agent.tags.marks
        # "Show numbers" alone changes no setting, and neither does hiding them.
        await agent._heard_here("show numbers", s.clock.now())
        await agent._heard_here("hide numbers", s.clock.now())
        assert settings() == [True, False]

    staying(check, on=False)


def test_the_model_changes_the_setting_only_by_the_users_word():
    async def check(s, agent):
        says(agent, "never mind, thanks")
        out = await agent.tool_act(["hide numbers"])
        assert out["ok"] and "did not ask" in out["done"][0] and agent.tags.on
        says(agent, "please get rid of those numbers")
        assert (await agent.tool_act(["hide numbers"]))["ok"] and not agent.tags.on
        says(agent, "I want the numbers to be there at all times")
        assert (await agent.tool_act(["always show numbers"]))["ok"] and agent.tags.on

    staying(check)


def test_a_grid_goes_without_the_setting():
    async def check(s, agent):
        agent.board = SimpleNamespace(grid=object(), everything=False, shown_at=0.0, read_at=0.0, confirm=False)
        await agent._number(Command("hide"), heard=True)
        assert agent.tags.on and agent.board is None

    staying(check)


def test_none_in_a_full_screen_app_or_while_the_screen_is_held():
    async def check(s, agent):
        s.full_screen = True
        s.changed()
        await asyncio.sleep(0.8)
        assert s.drawn[-1] == [] and not agent.tags.shown
        assert agent._asked("click three") is None
        s.full_screen = False
        agent.tags._soonest = 0.0
        s.changed()
        await asyncio.sleep(0.3)
        assert len(s.drawn[-1]) == 4
        s.frames_held = ("a private window", 0.0)
        await asyncio.sleep(0.2)
        assert s.drawn[-1] == []
        s.frames_held = None

    staying(check)


def test_the_setting_comes_with_the_session():
    from test_live_agent_refs import _session

    async def run():
        s = _session()
        for value, on in ((True, True), (False, False), (None, False)):
            more = {} if value is None else {"keep_numbers": value}
            await s.create({"modes": ["dry-run"], "displays": [{"id": 1}], **more})
            assert s.keep_numbers is on
        with pytest.raises(ValueError):
            await s.create({"modes": ["dry-run"], "displays": [{"id": 1}], "keep_numbers": "yes"})
        s.shows_numbers = lambda: True
        s.keep_numbers = True
        await s.live_start()
        assert s.live.tags.on
        tags = s.live.tags
        await s.live_stop()
        assert not tags.on

    asyncio.run(run())
