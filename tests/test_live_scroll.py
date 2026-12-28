"""Scrolling by what is on the page: posts to the top, pages to read nearly a
screen at a time, and the words for it."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from test_live_numbers import live, says

from glider.live import scroll
from glider.live.agent import EAR_DID
from glider.live.scroll import Ask, Scroller, command, view


@pytest.mark.parametrize(
    "said, ask",
    [
        ("Scroll down.", Ask("down")), ("scroll", Ask("down")), ("Go up", Ask("up")), ("page down", Ask("down")),
        ("just scroll down a little bit", Ask("down", 1, True)), ("scroll up slightly", Ask("up", 1, True)),
        ("scroll down two posts", Ask("down", 2)), ("scroll down 3 times", Ask("down", 3)),
        ("go to the next post", Ask("down")), ("previous tweet", Ask("up")), ("skip to the next article", Ask("down")),
        ("scroll down to the next post please", Ask("down")), ("scroll all the way up to the top", Ask("top")),
        ("go to the bottom of the page", Ask("end", page=True)),
        ("Stroll down.", Ask("down")), ("Stroll up.", Ask("up")),
        ("Scroll just a little bit down.", Ask("down", little=True)), ("scroll a bit up", Ask("up", little=True)),
    ],
)  # fmt: skip
def test_a_scroll_is_asked_for_in_many_ways(said, ask):
    assert command(said) == ask


def test_other_words_are_the_models():
    for said in ("scroll down and open the first one", "scroll the panel on the left", "keep scrolling", "go on",
                 "go to the next tab", "go back", "go home", "next page", "next", "again", "move on",
                 "stroll", "stroll on", "go for a stroll", "just a little bit down", "a little bit down the road"):  # fmt: skip
        assert command(said) is None, said
    assert command("next", "down") == command("again", "down") == Ask("down")  # right after a scroll
    assert command("Just a little bit down.", "up") == Ask("down", little=True)
    assert command("one more", "up") == Ask("up") and command("next tab", "down") is None


class Site:
    """A page in a browser window: content that moves under a header that may
    stay, side bars that do, and a wheel whose line is what it is here."""

    TOP, BOTTOM = 180, 1100

    def __init__(self, posts=(), header=0, line=41.7, length=20000, lazy=0, role="article", sticks_at=0):
        self.posts, self.header, self.line, self.length = list(posts), header, line, length
        self.lazy, self.role, self.sticks_at = lazy, role, sticks_at
        self.y, self.wheels, self.full = 0.0, [], 0

    async def read(self, full=False):
        self.full += full
        at = lambda y: round(self.TOP + y - self.y)  # noqa: E731
        rows = [dict(role="document", title="(3) Home", x=0, y=self.TOP, w=1580, h=self.BOTTOM - self.TOP)]
        y = self.header + self.sticks_at
        for h in self.posts:
            rows.append(dict(role=self.role, title="", x=400, y=at(y), w=750, h=h))
            y += h
        if full:
            stuck = max(self.sticks_at - self.y, 0)
            for i in range(2 if self.header else 0):
                rows.append(
                    dict(
                        role="link",
                        title=f"Tab {i}",
                        x=400 + 300 * i,
                        y=round(self.TOP + stuck + 6),
                        w=300,
                        h=self.header - 12,
                    )
                )
            rows += [dict(role="link", title=f"Menu {i}", x=60, y=self.TOP + 40 * i, w=120, h=30) for i in range(9)]
            rows += [
                dict(role="link", title=f"Link {i}", x=500, y=at(i * 90 + 200), w=100, h=20)
                for i in range(200)
                if self.TOP < at(i * 90 + 200) < self.BOTTOM
            ]
        return rows

    async def wheel(self, x, y, px):
        assert 400 <= x <= 1150 and self.TOP < y < self.BOTTOM
        self.wheels.append(px)
        self.y = min(max(self.y + px / 40 * self.line, 0), self.length)
        return None

    def scroller(self):
        return Scroller(self.read, self.wheel, lambda: (1920, 1200))

    def at_top(self):
        """How far under the header the nearest post starts."""
        y, best = self.header + self.sticks_at, None
        head = self.header if self.y >= self.sticks_at else 0
        for h in self.posts:
            d = y - self.y - head
            if best is None or abs(d) < abs(best):
                best = d
            y += h
        return best


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(scroll, "SETTLE_S", 0)
    monkeypatch.setattr(scroll, "SETTLE_MAX_S", 0.3)
    monkeypatch.setattr(scroll, "STILL_S", 0)


POSTS = [150, 125, 480, 795, 540, 130, 610, 330, 90 + 40, 700, 145, 260, 410, 520, 180, 640, 240] * 2


@pytest.mark.parametrize("header, line, sticks_at", [(66, 41.7, 0), (0, 41.7, 0), (66, 28, 0), (72, 55, 120)])
def test_every_scroll_puts_a_post_at_the_top_whole(header, line, sticks_at):
    """Half a screen a time cut a post there 24 times in 29 on such a page."""

    async def run():
        site = Site(POSTS, header, line, sticks_at=sticks_at)
        s = site.scroller()
        for n in range(16):
            before = site.y
            assert await s.move(Ask("down")) == "ok" and site.y > before, n
            if n:  # a header that sticks later is known after the first
                assert -5 <= site.at_top() <= 1.35 * line, (n, site.at_top())
        for _ in range(8):
            before = site.y
            assert await s.move(Ask("up")) == "ok" and site.y < before
            assert -5 <= site.at_top() <= 1.35 * line
        assert site.full < 16, "the long look only while the header is new"
        before = site.y
        await s.move(Ask("down", 3))
        assert -5 <= site.at_top() <= 1.35 * line and site.y - before > 300

    asyncio.run(run())


def test_tabs_that_slide_up_and_stick_are_not_the_page():
    """An X profile: nine tabs go 500 px and stay under the header, the posts
    go 833 (a real page, 22 Dec 2026)."""
    v = lambda posts, tabs: scroll.View(  # noqa: E731
        [dict(role="tab", title=f"Tab {i}", x=270 + 80 * i, y=tabs, w=70, h=50) for i in range(9)],
        640, 184, 1107, posts, 267, 1015,
    )  # fmt: skip
    before = v([(990, 629), (1618, 671), (2288, 621)], 750)
    after = v([(157, 629), (785, 671), (1455, 621)], 250)
    assert scroll.moved(before, after, 800)[0] == 833
    after = v([(157, 629), (785, 671), (1455, 621)], 190)
    assert scroll.moved(before, after, 800) == (833, 244)  # and they are its header


def test_a_post_taller_than_the_screen_is_read_to_its_end():
    async def run():
        site = Site([200, 2600, 300, 300, 300], 66)
        s = site.scroller()
        await s.move(Ask("down"))
        assert abs(site.at_top()) < 60  # the tall one
        seen = [site.y]
        for _ in range(4):
            await s.move(Ask("down"))
            seen.append(site.y)
        steps = [b - a for a, b in zip(seen, seen[1:])]
        assert max(steps) <= 0.9 * (920 - 66), "nothing of it was passed over"

    asyncio.run(run())


def test_a_page_to_read_keeps_its_last_lines_in_sight():
    async def run():
        for site in (Site(line=41.7), Site([4000], line=30)):  # one article is a page, not a feed
            s = site.scroller()
            for _ in range(4):
                before = site.y
                assert await s.move(Ask("down")) == "ok"
                assert 0.74 * 920 <= site.y - before <= 0.92 * 920
            assert site.full <= 6 and len(site.wheels) <= 6
            before = site.y
            await s.move(Ask("up", 1, True))
            assert 0.1 * 920 < before - site.y < 0.25 * 920

    asyncio.run(run())


def test_the_end_of_a_feed_is_said():
    async def run():
        site = Site([300] * 6, length=100)
        s = site.scroller()
        await s.move(Ask("down"))
        assert await s.move(Ask("down")) == "end"
        site.y = 0
        assert await s.move(Ask("up")) == "end"

    asyncio.run(run())


def test_a_browser_that_reports_late_is_not_at_its_end():
    """The page moves at once, its positions come a second later."""

    async def run():
        site = Site(POSTS, 66)
        late, now = [], {}

        async def read(full=False):
            rows = await site.read(full)
            late.append(rows)
            return late[max(0, len(late) - 1 - 5)] if now.get("moving") else rows

        s = Scroller(read, site.wheel, lambda: (1920, 1200))
        for _ in range(3):
            await s.move(Ask("down"))
        now["moving"] = True
        del late[:]
        for _ in range(6):
            before = site.y
            assert await s.move(Ask("down")) == "ok" and site.y > before
            assert -5 <= site.at_top() <= 56

    asyncio.run(run())


def test_places_told_while_the_page_glides_are_not_where_it_stops():
    """A window in view: the wheel's 800 px come as 90, 300, 300, 620, 800."""

    async def run():
        site = Site(POSTS, 66)
        real, glide = site.wheel, []

        async def wheel(x, y, px):
            start = site.y
            await real(x, y, px)
            end = site.y
            glide[:] = [start + (end - start) * k for k in (0, 0.1, 0.4, 0.4, 0.4, 0.8)]

        async def read(full=False):
            y = site.y
            site.y = glide.pop(0) if glide else y
            try:
                return await site.read(full)
            finally:
                site.y = y

        s = Scroller(read, wheel, lambda: (1920, 1200))
        for n in range(10):
            assert await s.move(Ask("down")) == "ok"
            if n:
                assert -5 <= site.at_top() <= 56, n

    asyncio.run(run())


def test_what_is_a_feed():
    doc = dict(role="document", title="x", x=0, y=100, w=1500, h=1000)
    item = lambda role, y, h, x=300, w=700: dict(role=role, title="", x=x, y=y, w=w, h=h)  # noqa: E731
    frame = (1920, 1200)
    assert view([], frame) is None and view([item("article", 1, 300)], frame) is None  # a desktop app
    assert len(view([doc, item("article", 100, 300), item("article", 400, 300)], frame).posts) == 2
    # Tall list items one under the other; not the lines of a list in a text.
    assert len(view([doc, *(item("row", 100 + 300 * i, 300) for i in range(4))], frame).posts) == 4
    assert not view([doc, *(item("row", 100 + 30 * i, 30) for i in range(30))], frame).posts
    assert not view([doc, *(item("row", 100 + 500 * i, 200) for i in range(4))], frame).posts
    # Cards beside a feed are not in it.
    cards = [item("article", 100 + 200 * i, 180, x=1100, w=300) for i in range(2)]
    v = view([doc, *(item("article", 100 + 300 * i, 300) for i in range(5)), *cards], frame)
    assert len(v.posts) == 5 and v.x == 650


# ------------------------------------------------------------------ in Live
def on(site, s, agent):
    """The session shows `site`, and its wheel turns there."""
    act = s.live_act

    async def wheel(lines, **kw):
        w = lines[0].split()
        if w[0] == "scroll":
            await site.wheel(int(w[1]), int(w[2]), int(w[4]))
        return await act(lines, **kw)

    s.live_act, s.areas, s.platform, s.reads_pages = wheel, site.read, "windows", lambda: True
    agent._frame_size = lambda: (1920, 1200)


def test_scroll_down_is_done_here_once():
    async def check(s, agent):
        site = Site(POSTS, 66)
        on(site, s, agent)
        agent.ear = SimpleNamespace(started_t=s.clock.now())
        await agent._heard_here("Scroll down.", s.clock.now())
        y = site.y
        assert y > 0
        # What the model sent after 20 of the user's scrolls, up to 12 s on.
        for late in (["scroll down"], ["scroll down", "scroll down", "scroll down"]):
            assert (await agent.tool_act(late))["note"] == EAR_DID
        assert site.y == y
        await agent._heard_here("next", s.clock.now())
        assert site.y > y and -5 <= site.at_top() <= 56
        await agent._heard_here("scroll to the top", s.clock.now())
        assert s.ran[-1].endswith("+home")
        site.length = site.y
        await agent._heard_here("scroll down", s.clock.now())
        assert s.told[-1] == "That is the end"

    live(check)


def test_the_next_one_is_heard_while_the_last_still_scrolls():
    async def check(s, agent):
        site = Site(POSTS, 66)
        on(site, s, agent)
        agent.ear = SimpleNamespace(started_t=0)
        await agent._heard_here("scroll down", s.clock.now())
        y, began = site.y, s.clock.now() - 0.3  # spoken before that one was done
        await agent._heard_here("next", began)
        assert site.y > y
        # The model did it first: not again.
        agent._scrolled = False
        agent._ear_did = None
        says(agent, "scroll down")
        assert (await agent.tool_act(["scroll down"]))["ok"]
        y = site.y
        await agent._heard_here("scroll down", s.clock.now() - 0.3)
        assert site.y == y

    live(check)


def test_the_lines_a_scroll_sends_are_lines_the_parser_takes():
    from glider.commands import Command, parse_line

    for text in ("press ctrl+home", "press ctrl+end", "scroll 775 640 0 7800", "scroll 775 640 0 -7800"):
        assert isinstance(parse_line(text, width=1920, height=1200), Command), text


def test_a_page_that_does_not_tell_is_turned_once():
    async def run():
        site = Site(line=40)
        blank = lambda full=False: _only_page(site)  # noqa: E731
        s = Scroller(blank, site.wheel, lambda: (1920, 1200))
        for _ in range(2):
            before = site.y
            assert await s.move(Ask("down")) == "ok"
            assert 0.7 * 920 < site.y - before < 0.92 * 920

    asyncio.run(run())


async def _only_page(site):
    return (await site.read())[:1]


def test_a_place_in_pixels_is_the_page():
    async def check(s, agent):
        says(agent, "scroll")
        assert (await agent.tool_act(["scroll 640 400 0 600"]))["ok"] and s.ran == ["scroll 640 415 0 480"]
        assert (await agent.tool_act(["scroll 640 400 0 -600"]))["ok"] and s.ran[-1] == "scroll 640 415 0 -480"

    live(check)


def test_the_models_scroll_goes_by_the_page_too():
    async def check(s, agent):
        site = Site(POSTS, 66)
        on(site, s, agent)
        says(agent, "scroll to the next post")
        assert (await agent.tool_act(["scroll down"]))["ok"]
        says(agent, "keep scrolling")
        out = await agent.tool_act(["scroll down", "wait 10", "scroll down"])
        assert out["ok"] and len(out["done"]) == 3 and -5 <= site.at_top() <= 56

    live(check)


def test_a_panel_is_scrolled_by_name_and_the_page_when_it_has_none():
    async def check(s, agent):
        says(agent, "scroll the letters")
        out = await agent.tool_act(['scroll @"Weekend letters" down'])
        assert out["ok"] and s.ran[-1] == "scroll 250 365 0 480"
        for line in ('scroll @"the main feed" 0 600', 'scroll @"purple panel" up 2'):
            agent._scrolled = False
            assert (await agent.tool_act([line]))["ok"], line
        assert s.ran[-2:] == ["scroll 640 415 0 480", "scroll 640 415 0 -960"]

    live(check)


def test_an_older_client_scrolls_half_a_screen():
    async def check(s, agent):
        await agent._heard_here("scroll down a little", s.clock.now())
        assert s.ran == ["scroll 640 415 0 200"]

    live(check)
