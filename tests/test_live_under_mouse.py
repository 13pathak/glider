"""A scroll goes to what is under the mouse: a pop-up over an article, as on
Ram's screen of 27 December 2026, and a drag holds the button."""

from __future__ import annotations

import asyncio

import pytest
import test_live_glide
from test_live_numbers import live
from test_live_scroll import POSTS, Site

from glider.live import cursor, scroll
from glider.live.cursor import PICKED
from glider.live.scroll import Ask

INSIDE = (1600, 500)  # on the pop-up, in frame pixels


class PopUp(Site):
    """A page 1580 wide with a pop-up over its right side. At its end a
    browser hands the wheel on to the page."""

    def __init__(self, *a, high=500, **kw):
        super().__init__(*a, **kw)
        self.high, self.inner, self.at = high, 0.0, []

    async def read(self, full=False):
        rows = await super().read(full)
        rows[0]["w"] = 1900
        if full:
            rows.append(dict(role="button", title="Save", x=1700, y=700 - round(self.inner), w=60, h=30))
        return rows

    async def wheel(self, x, y, px):
        self.at.append((x, y))
        if x >= 1500 and self.high:
            was, self.inner = self.inner, min(max(self.inner + px / 40 * self.line, 0), self.high)
            if self.inner != was:
                self.wheels.append(px)
                return None
        self.wheels.append(px)
        self.y = min(max(self.y + px / 40 * self.line, 0), self.length)
        return None


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name, s in (("SETTLE_S", 0), ("SETTLE_MAX_S", 0.05), ("STILL_S", 0), ("BOX_SETTLE_S", 0), ("BOX_LOOK_S", 0.02)):
        monkeypatch.setattr(scroll, name, s)


@pytest.mark.parametrize("posts", [(), POSTS])
@pytest.mark.parametrize("pointed", [True, False])
def test_the_pop_up_scrolls_and_the_page_stays(posts, pointed):
    async def run():
        site = PopUp(posts)
        s = site.scroller()
        assert await s.under(Ask("down"), *INSIDE, pointed) == "ok"
        assert site.inner > 200 and site.y == 0 and s.knows(*INSIDE)
        assert await s.back() == "ok" and site.inner == 0
        assert await s.under(Ask("down"), *INSIDE, pointed) == "ok"
        assert await s.back(little=True) == "ok" and 0 < site.inner < 100

    asyncio.run(run())


def test_at_the_end_of_the_pop_up_the_page_is_put_back():
    async def run():
        site = PopUp()
        s = site.scroller()
        seen = [await s.under(Ask("down"), *INSIDE, True) for _ in range(5)]
        assert seen[:2] == ["ok", "ok"] and seen[-1] == "end"
        assert site.inner == site.high and abs(site.y) < 1
        assert await s.under(Ask("top"), *INSIDE, True) == "ok" and site.inner == 0 and abs(site.y) < 1

    asyncio.run(run())


def test_beside_an_article_it_is_the_page():
    """The margin of a page is no panel: the scroll is as long as ever."""

    async def run():
        plain, margin = Site(), PopUp(high=0)
        await plain.scroller().move(Ask("down"))
        s = margin.scroller()
        assert await s.under(Ask("down"), *INSIDE, False) == "ok" and s.box is None
        assert abs(margin.y - plain.y) < 90, (margin.y, plain.y)
        assert await s.back() == "ok" and abs(margin.y) < 1

    asyncio.run(run())


def test_beside_a_feed_no_post_is_skipped():
    async def run():
        site, plain = PopUp(POSTS, 66, high=0), Site(POSTS, 66)
        s, p = site.scroller(), plain.scroller()
        for way in ["down"] * 12 + ["up"] * 5:
            assert await s.under(Ask(way), *INSIDE, False) == "ok"
            assert await p.move(Ask(way)) == "ok"
            assert -10 <= site.at_top() <= 1.4 * site.line, (way, site.at_top())
            assert abs(site.y - plain.y) < 60, (way, site.y, plain.y)

    asyncio.run(run())


def test_in_the_text_the_mouse_changes_nothing_unless_put_there():
    async def run():
        s = PopUp().scroller()
        assert await s.under(Ask("down"), 800, 500, False) is None  # the hand on the article
        assert await s.under(Ask("top"), *INSIDE, False) is None  # not known to scroll: the page's top
        assert await s.under(Ask("down"), 1600, 100, True) is None  # the browser's own bars

    asyncio.run(run())


@pytest.mark.parametrize(
    "said", ["scroll the page", "scroll the page down", "scroll down the page", "scroll the article"]
)
def test_the_page_can_be_named(said):
    assert scroll.command(said) == Ask("down", page=True)
    assert not scroll.command("page down").page and not scroll.command("scroll down").page


def on(monkeypatch, s, agent, site):
    """Ram's screen in Live: the frame is as large as the screen."""
    hand, at, hears = test_live_glide.on(monkeypatch, s, agent, site)
    for name, v in (("SETTLE_MAX_S", 0.05), ("BOX_SETTLE_S", 0), ("BOX_LOOK_S", 0.02)):
        monkeypatch.setattr(scroll, name, v)
    monkeypatch.setattr(type(agent), "_in_frame", staticmethod(lambda x, y, frame, display: (x, y)))
    act = s.live_act

    async def moves(lines, **kw):
        w = lines[-1].split()
        s.ran.append(lines[-1])
        if w[0] == "scroll":
            await site.wheel(int(w[1]), int(w[2]), int(w[4]))
        elif w[0] == "press":
            return await act(lines, **kw)
        at[:] = [int(v) for v in (w[3:5] if w[0] == "drag" else w[1:3])]
        return [f"{lines[-1]} (ok)"]

    s.live_act = moves
    return hand, at, hears


def test_scroll_down_stays_in_the_pop_up_until_the_page_is_named(monkeypatch):
    async def check(s, agent):
        site = PopUp()
        _, at, hears = on(monkeypatch, s, agent, site)
        at[:] = INSIDE
        await hears("Scroll down.")
        assert site.inner > 0 and site.y == 0
        for _ in range(4):
            await hears("Scroll down.")
        assert site.inner == site.high and abs(site.y) < 1 and tuple(at) == INSIDE
        assert "That is the end" in str(s.told) + str(s.ran) or agent._ear_status.endswith("nothing more that way)")
        await hears("Scroll up.")
        assert site.inner < site.high and abs(site.y) < 1
        inner = site.inner
        await hears("Scroll the page down.")
        assert site.y > 300 and site.inner == inner
        y = site.y
        await hears("Scroll down.")
        assert site.y > y and site.inner == inner  # and it goes on with the page

    live(check)


def test_a_button_glider_clicked_does_not_hold_the_scroll(monkeypatch):
    """ "Click Home" leaves the mouse on a side bar: the feed is meant."""

    async def check(s, agent):
        site = PopUp()
        _, at, hears = on(monkeypatch, s, agent, site)
        await agent._press(None, *INSIDE, "click", "click")
        await hears("Scroll down.")
        assert site.inner == 0 and site.y > 300

    live(check)


def test_keep_scrolling_stays_in_the_pop_up(monkeypatch):
    async def check(s, agent):
        site = PopUp(POSTS, high=3000)
        hand, at, hears = on(monkeypatch, s, agent, site)
        at[:] = INSIDE

        def turn(units):
            hand.units.append(units)
            if tuple(at) == INSIDE and 0 <= site.inner + units <= site.high:
                site.inner += units
            else:
                site.y = max(0, site.y + units)

        hand.turn = turn
        await hears("Scroll down.")
        inner = site.inner
        await hears("Keep scrolling.")
        await test_live_glide.until(lambda: site.inner > inner + 200)
        assert site.y == 0 and tuple(at) == INSIDE
        await test_live_glide.until(lambda: agent.glide is None, 8)  # at its end
        assert site.inner > 2900

    live(check)


# ------------------------------------------------------------------ dragging
@pytest.mark.parametrize(
    "said",
    ["Click and drag down please", "Left keep left click and drag down.", "Click and hold and drag down",
     "hold the mouse and drag it down", "press and drag that scroller down"],
)  # fmt: skip
def test_click_and_drag_holds_the_button(said):
    ask = cursor.command(said)
    assert ask is not None and ask.drag and (ask.dx, ask.dy) == (0, 1), said


def test_drag_it_needs_a_place():
    for said in ("Drag it down, that scroller.", "uh and drag down.", "drag down"):
        assert cursor.command(said) is None and cursor.command(said, PICKED).drag, said
    assert not cursor.command("drag the cursor down").drag
    for said in ("drag the file to the folder", "click and drag the file into the bin", "drag"):
        assert cursor.command(said, PICKED) is None, said
    more = cursor.command("a bit more", cursor.command("click and drag down"))
    assert more.drag and more.size == "little"
    assert cursor.line("drag down a lot").line == "drag down a lot" and cursor.line('drag @"left" @"right"') is None
    assert cursor.line("drag 10 20 30 40") is None and not cursor.line("cursor down").drag


def test_a_drag_goes_from_the_mouse(monkeypatch):
    async def check(s, agent):
        _, at, hears = on(monkeypatch, s, agent, PopUp())
        at[:] = INSIDE
        await hears("Click and drag down please")
        assert s.ran[-1] == "drag 1600 500 1600 540" and not s.told
        await hears("A lot more.")
        assert s.ran[-1].startswith("drag 1600 540 1600 ")
        await hears("Drag it up.")
        assert s.ran[-1].startswith("drag ") and at[1] < 640

    live(check)
