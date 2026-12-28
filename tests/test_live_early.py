"""Commands done before the user is surely done, what was read ahead for them,
and what Glider learns of a voice."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from test_live_cursor import screen
from test_live_grid import picture
from test_live_numbers import live, says
from test_live_scroll import POSTS, Site, on

from glider.live import learned
from glider.live.agent import EAR_DID
from glider.live.base import LiveEvent
from glider.live.ear import RATE, Ear
from glider.live.learned import PHRASES, Learned, Lesson, learnable

LOUD, QUIET = b"\x00\x20\x00\xe0" * (RATE // 50), b"\0\0" * (RATE // 25)  # 40 ms


# ------------------------------------------------------------------ the ear
def ears(check, words, acts=True, knows=True, careful=False):
    """`words(seconds)`: what the speech model writes for so much sound."""

    async def run():
        log, clock = [], [0.0]

        async def transcribe(pcm, rate):
            log.append("read")
            return words(len(pcm) / 2 / rate)

        async def heard(text, started):
            log.append(("whole", text, round(clock[0] - started, 2)))

        async def early(text, started):
            log.append(("early", text, round(clock[0] - started, 2)))
            return acts

        ear = Ear(
            heard, lambda: clock[0], transcribe, early=early, knows=lambda text: knows, careful=lambda text: careful
        )
        task = asyncio.create_task(ear.run())
        await asyncio.sleep(0)

        async def talk(*parts):
            """(sound, seconds) after the other, as the client sends it."""
            for what, seconds in parts:
                for _ in range(round(seconds * 25)):
                    clock[0] += 0.04
                    ear.feed(what)
                    for _ in range(6):
                        await asyncio.sleep(0)

        await talk((QUIET, 0.4))
        log.clear()
        try:
            await check(ear, talk, log)
        finally:
            task.cancel()

    asyncio.run(run())


def test_it_acts_in_the_first_pause_and_only_once():
    async def check(ear, talk, log):
        await talk((LOUD, 0.6), (QUIET, 0.16))
        assert log == ["read"], "read, but not sure yet"
        await talk((QUIET, 0.04))
        assert log[1][:2] == ("early", "show grid") and log[1][2] < 0.8
        await talk((QUIET, 1.0))
        assert len(log) == 2, "the end of it brings nothing new"

    ears(check, lambda s: "show grid")


def test_a_click_waits_for_the_end_but_is_read_by_then():
    async def check(ear, talk, log):
        await talk((LOUD, 0.6), (QUIET, 0.44))
        assert log[0] == "read" and [x[0] for x in log[1:]] == ["early"], log
        await talk((QUIET, 0.08))
        assert log[2][:2] == ("whole", "click 53 A") and log.count("read") == 1

    ears(check, lambda s: "click 53 A", acts=False)


def test_what_the_first_look_missed_is_done_after_the_second():
    async def check(ear, talk, log):
        ear.knows = lambda text: text == "show grid"
        early = ear.early

        async def if_known(text, started):
            return ear.knows(text) and await early(text, started)

        ear.early = if_known
        await talk((LOUD, 0.6), (QUIET, 0.24))
        assert log[:2] == ["read", "read"], log
        assert log[2][:2] == ("early", "show grid")
        await talk((QUIET, 0.6))
        assert len(log) == 3

    ears(check, lambda s: "show grid" if s > 1.05 else "show")


def test_a_square_of_the_grid_is_read_twice():
    async def check(ear, talk, log):
        await talk((LOUD, 0.6), (QUIET, 0.6))
        assert log.count("read") == 2 and log[-1][:2] == ("whole", "click 53 A")

    # The first look, after 120 ms, cuts off the letter.
    ears(check, lambda s: "click 53 A" if s > 0.95 else "click 53", acts=False, careful=True)


def test_what_the_pause_did_not_tell_is_read_again_whole():
    async def check(ear, talk, log):
        await talk((LOUD, 0.6), (QUIET, 0.6))
        assert log.count("read") == 3 and log[-1][:2] == ("whole", "shogrid")

    ears(check, lambda s: "shogrid", acts=False, knows=False)


def test_who_goes_on_is_heard_whole():
    async def check(ear, talk, log):
        await talk((LOUD, 0.6), (QUIET, 0.28), (LOUD, 0.6), (QUIET, 0.6))
        assert [x[:2] for x in log if x != "read"] == [("early", "short"), ("early", "long")]
        log.clear()
        # A pause between words is none: nothing is done in it.
        await talk((LOUD, 0.6), (QUIET, 0.16), (LOUD, 0.6), (QUIET, 0.6))
        assert [x[:2] for x in log if x != "read"] == [("early", "long")]

    ears(check, lambda s: "long" if s > 1.2 else "short")


def test_what_began_early_is_put_right_however_long_it_got():
    async def check(ear, talk, log):
        ear.early = lambda text, started: only_first(text)
        first = [True]

        async def only_first(text):
            log.append(("early", text))
            return first and first.pop()

        await talk((LOUD, 0.6), (QUIET, 0.28), (LOUD, 7), (QUIET, 0.6))
        assert log[-1][:2] == ("whole", "x"), log
        log.clear()
        await talk((LOUD, 7), (QUIET, 0.6))
        assert log == [], "a long request is the model's"

    ears(check, lambda s: "x")


def test_a_soft_last_word_after_something_was_done_is_heard():
    soft = b"\x68\x00\x98\xff" * (RATE // 50)  # -50 dB, no voice for the VAD

    async def check(ear, talk, log):
        await talk((LOUD, 0.6), (QUIET, 0.28), (soft, 0.08), (QUIET, 0.7))
        assert [x[:2] for x in log if x != "read"] == [("early", "x"), ("early", "x")]

    ears(check, lambda s: "x")


# ------------------------------------------------------------------ in Live
def speaks(agent, s):
    """One utterance: its first part in a pause, then all of it."""
    agent.ear = SimpleNamespace(started_t=s.clock.now(), starts=1)

    async def say(first, whole=None):
        await asyncio.sleep(0.03)
        t = agent.ear.started_t = s.clock.now()
        agent.ear.starts += 1
        did = await agent.early.heard(first, t)
        if whole or not did:
            await agent._heard_here(whole or first, t)
        return did

    return say


def test_only_what_can_be_undone_is_done_early(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        for text in ("Show grid.", "open grid", "Show numbers", "hide grid", "Scroll down.", "scroll up two posts",
                     "next post", "Next tab", "keep scrolling"):  # fmt: skip
            assert agent.early._ask(text) is not None, text
        agent._last_way = (s.clock.now(), "down")
        for text in ("Next.", "again", "up", "scroll", "more", "click 53 A", "seven", "close this tab", "new tab", "stop",
                     "switch desktop", "take a screenshot", "scroll to the top", "click here", "move cursor left"):  # fmt: skip
            assert agent.early._ask(text) is None, text
        agent.glide = SimpleNamespace()
        for text in ("Stop.", "wait", "faster", "slower"):
            assert agent.early._ask(text) is not None, text
        for text in ("up", "go on"):
            assert agent.early._ask(text) is None, text
        agent.glide = None

    live(check)


def test_a_scroll_goes_on_with_what_follows():
    async def check(s, agent):
        site = Site(POSTS, 66)
        on(site, s, agent)
        say = speaks(agent, s)
        assert await say("Scroll down.")
        one, turns = site.y, len(site.wheels)
        assert one > 0
        await agent._heard_here("Scroll down, please.", agent.ear.started_t)
        assert site.y == one and len(site.wheels) == turns, "the same, said politely"
        # What three posts are when said in one go.
        whole = Site(POSTS, 66)
        await whole.scroller().move(learned.scroll.Ask("down", 3))
        site.y = 0.0
        await say("Scroll down.", "Scroll down three posts.")
        assert abs(site.y - whole.y) < 60, (site.y, whole.y)
        site.y = 0.0
        await say("Scroll down.", "Scroll down. Scroll down.")
        assert site.y > one

    live(check)


def test_a_second_pause_does_not_start_it_all_again():
    async def check(s, agent):
        site = Site(POSTS, 66)
        on(site, s, agent)
        moves = []

        async def move(ask, by="model", started=None):
            moves.append((ask.way, ask.count))
            return "scroll down (ok)"

        agent._scroll = move

        async def transcribe(pcm, rate):
            return "Scroll down three posts." if len(pcm) / 2 / rate > 1.2 else "Scroll down."

        ear = agent.ear = Ear(
            agent._heard_here,
            s.clock.now,
            transcribe,
            early=agent.early.heard,
            knows=agent._knows,
            began=agent._get_ready,
        )
        task = asyncio.create_task(ear.run())
        for what, chunks in ((QUIET, 5), (LOUD, 15), (QUIET, 7), (LOUD, 15), (QUIET, 7), (QUIET, 15)):
            for _ in range(chunks):
                ear.feed(what)
                await asyncio.sleep(0.005)
        task.cancel()
        assert moves == [("down", 1), ("down", 2)] and not ear.errors

    live(check)


def test_a_little_moves_back_only_the_difference():
    async def check(s, agent):
        for posts in (POSTS, ()):
            site = Site(posts, 66)
            on(site, s, agent)
            agent._scroller, say = None, speaks(agent, s)
            site.y = 3000.0
            await say("Scroll down.")
            turns = len(site.wheels)
            # As the user said it: with half a second in the middle.
            await agent._heard_here("Scroll down a bit more.", agent.ear.started_t)
            assert len(site.wheels) == turns + 1 and 150 < site.y - 3000 < 260, (site.y, site.wheels)
            assert (await agent.tool_act(["scroll down"]))["note"] == EAR_DID

    live(check)


def test_what_was_meant_otherwise_is_taken_back(monkeypatch):
    async def check(s, agent):
        site = Site(POSTS, 66)
        on(site, s, agent)
        say = speaks(agent, s)
        await say("Scroll down.")
        at = site.y
        await say("Scroll down.", "Scroll down the list of chats on the left")
        assert abs(site.y - at) < 60 and agent._ear_did is None, "the model does it"
        # Said with "and", it stays; the model does the rest, and not it again.
        await say("Scroll down.", "Scroll down and open the first video")
        assert site.y > at + 60 and agent._ear_did is None
        y = site.y
        assert (await agent.tool_act(["scroll down"]))["repeat"] and site.y == y

    live(check)


def test_a_grid_stays_for_its_number_and_goes_for_other_words(monkeypatch):
    async def check(s, agent):
        _, near = screen(monkeypatch, s)
        drawn, say = picture(s), speaks(agent, s)
        assert await say("Show grid.") and agent.board.grid
        await agent._heard_here("Show grid on the screen.", agent.ear.started_t)
        assert len(drawn) == 1
        await say("Show grid.", "Show grid. 53 A.")
        assert s.ran[-1].startswith("move ") and agent.board is None
        await say("Show grid.")
        assert await say("High grid.") and agent.board is None
        await say("Show numbers.")
        assert await say("High numbers.") and agent.board is None
        await say("Show grid.")
        assert not await say("Cancel.") and agent.board is None, "done, but only at the end"
        await say("Show grid.", "Show grid lines in this sheet")
        assert agent.board is None and agent._ear_did is None
        await say("Show grid.", "Show numbers")
        assert agent.board.everything

    live(check)


def test_the_next_tab_is_left_again():
    async def check(s, agent):
        s.platform = "windows"
        say = speaks(agent, s)
        await say("Next tab.")
        assert s.ran == ["press ctrl+tab"]
        await agent._heard_here("Next tab please.", agent.ear.started_t)
        assert (await agent.tool_act(["press ctrl+tab"]))["note"] == EAR_DID and len(s.ran) == 1
        await say("Next tab.", "Next tab and play the song")
        assert s.ran[1:] == ["press ctrl+tab", "press ctrl+shift+tab"] and agent._ear_did is None

    live(check)


# ------------------------------------------------------------------ read ahead
def test_the_page_is_read_while_the_user_speaks():
    async def check(s, agent):
        site = Site(POSTS, 66)
        on(site, s, agent)
        say, reads = speaks(agent, s), []

        async def areas(full=False):
            reads.append(len(site.wheels))
            return await site.read(full)

        s.areas = areas
        agent._get_ready()
        await asyncio.sleep(0.01)
        assert reads == [0]
        await say("Scroll down.")
        assert reads.count(0) == 1, "nothing more was read before the wheel turned"
        # Read before something else was done: not used.
        agent._get_ready()
        await asyncio.sleep(0.01)
        agent.last_act_t = s.clock.now() + 1
        n = len(reads)
        await agent._areas()
        assert len(reads) == n + 1

    live(check)


def test_a_click_in_the_grid_uses_the_list_only_while_nothing_changed(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        say, asked, clickable = speaks(agent, s), [], s.clickable

        async def counted():
            asked.append(1)
            return await clickable()

        s.clickable = counted
        await say("Show grid.")
        agent._get_ready()
        await asyncio.sleep(0.01)
        assert await agent._clickable() and len(asked) == 1
        s.ring.changes += 1
        assert await agent._clickable() and len(asked) == 2

    live(check)


def test_a_slow_page_is_read_ahead_only_while_it_is_scrolled():
    async def check(s, agent):
        site = Site(POSTS, 66)
        on(site, s, agent)
        agent._get_ready()
        assert agent._ready is not None
        agent._drop_ready()
        agent._page_read_s = 1.1  # it holds up the sound, and "show grid"
        agent._get_ready()
        assert agent._ready is None
        agent._last_way = (s.clock.now(), "down")
        agent._get_ready()
        assert agent._ready is not None

    live(check)


# ------------------------------------------------------------------ the voice
@pytest.mark.parametrize(
    "text, phrase",
    [("Sugar grid.", "show grid"), ("Hide bread", "hide grid"), ("Show members", "show numbers"),
     ("Scroll town", "scroll down"), ("Keep strolling", "keep scrolling"), ("Pastor", "faster")],
)  # fmt: skip
def test_a_hearing_is_learned(text, phrase):
    file = Learned()
    assert file.meant(text) == text
    assert file.add(text, phrase) and file.meant(text) == phrase
    assert Learned().meant(text.upper()) == phrase, "kept"
    file.forget()
    assert Learned().meant(text) == text


def test_what_means_something_is_never_learned():
    for text in ("scroll up", "click seven", "53 A", "close this tab", "next", "stop", "yes", "Okay.", "thank you", "no",
                 "what is the weather", "hi Greg", "so good", "your number", "cool", "school", "that's true", "call up", "the", "show me the way to the station", "delete it"):  # fmt: skip
        for phrase in PHRASES:
            assert not learnable(text, phrase), (text, phrase)
    assert not learnable("scroll dup", "scroll down"), "nearer to another"
    file = Learned()
    assert not file.add("sugar grid", "click seven")
    file.known["scroll dow"] = "scroll up"
    assert not file.add("scroll dow", "scroll down") and file.meant("scroll dow") == "scroll dow"
    learned.path().write_text('{"known": {"yes": "show grid", "sugar grid": "delete it"}, "seen": 3}')
    assert Learned().known == {}


def test_a_lesson_from_end_to_end():
    file = Learned()
    lesson, t = Lesson(file, 0.0), 0.0
    assert "show grid" in lesson.ask()
    assert "Again" in lesson.heard("Sugar grid", t)
    assert file.known == {}, "once is not enough for so little alike"
    assert "Again" in lesson.heard("Sugar grid", t) and file.known
    assert "hide grid" in lesson.heard("Sugar grid", t)
    for _ in range(3):
        assert "Again" in lesson.heard("something else entirely", t)
    assert "show numbers" in lesson.heard("something else entirely", t), "it does not insist"
    while not lesson.over:
        out = lesson.heard(PHRASES[lesson.i], t)
    assert "1 new way " in out and file.known == {"sugar grid": "show grid"}
    lesson = Lesson(file, 0.0)
    assert not lesson.late(30) and lesson.late(50)
    assert "Nothing" in lesson.heard("Cancel.", 1.0) and lesson.over


def test_learn_my_voice_in_live(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        say = speaks(agent, s)
        await say("Learn my voice.")
        assert "show grid" in s.told[-1]
        assert not await say("Show grid.") and agent.board is None, "said to be learned"
        assert (await agent.tool_act(["show grid"]))["note"] == EAR_DID and agent.board is None
        await say("Snow grid.")
        assert "hide grid" in s.told[-1]
        await say("Cancel.")
        assert agent.lesson is None
        assert await say("Snow grid.") and agent.board.grid
        await say("Forget my voice.")
        assert agent.learned.known == {}

    live(check)


def test_the_model_can_begin_the_lesson():
    async def check(s, agent):
        speaks(agent, s)
        agent.ear.started_t = s.clock.now()
        says(agent, "please learn my voice")
        assert (await agent.tool_act(["learn my voice"]))["ok"]
        assert agent.lesson is not None and "show grid" in s.told[-1]

    live(check)


def test_what_the_model_understood_twice_is_learned(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        say = speaks(agent, s)
        for _ in range(2):
            assert agent.learned.meant("sugar grid") == "sugar grid"
            await say("Sugar grid.")
            says(agent, "show grid")
            assert (await agent.tool_act(["show grid"]))["ok"]
            await agent.hide_numbers()
        assert agent.learned.meant("Sugar grid") == "show grid"
        # The model's scroll was for later words than these.
        await say("scroll town")
        agent.ear.started_t += 1
        agent._notice("scroll down")
        assert "scroll town" not in agent.learned.seen

    live(check)


# ------------------------------------------------------------------ "show grid"
async def hears_live(agent, *parts):
    """The online model writes down what the user says."""
    for i, text in enumerate(parts):
        await agent._on_event(LiveEvent("transcript_in", text=text, final=i == len(parts) - 1))
    await asyncio.sleep(0.05)


async def talks(agent, s, pc):
    """The user speaks, and this computer writes `pc`, no command."""
    await asyncio.sleep(0.03)
    t = agent.ear.started_t = s.clock.now()
    agent.ear.starts += 1
    await agent._on_event(LiveEvent("activity", active=True))
    await agent._heard_here(pc, t)


def test_the_models_transcript_is_enough_for_a_grid(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        speaks(agent, s)
        for pc in ("Sure, good.", "So good."):  # as in the log of 27 Dec 2026
            await talks(agent, s, pc)
            await hears_live(agent, "Show", " grid.")
            assert agent.board.grid, pc
            assert (await agent.tool_act(["show numbers"]))["note"] == EAR_DID and agent.board.grid
            await agent.hide_numbers()
        # Numbers show, and a grid is asked for.
        await talks(agent, s, "Show numbers")
        assert agent.board.everything
        await talks(agent, s, "So good.")
        await hears_live(agent, "Show grid")
        assert agent.board.grid

    live(check)


def test_a_transcript_that_goes_on_takes_the_grid_away(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        speaks(agent, s)
        await talks(agent, s, "sure")
        await hears_live(agent, "Show grid", " lines in this sheet")
        assert agent.board is None and agent._ear_did is None, "the model does it"
        # Done here already: not a second time.
        drawn = picture(s)
        await talks(agent, s, "Show grid.")
        await hears_live(agent, "Show grid.")
        assert len(drawn) == 1

    live(check)


def test_show_numbers_for_a_grid_shows_the_grid(monkeypatch):
    async def check(s, agent):
        screen(monkeypatch, s)
        for said, line, grid in (("Show grid.", "show numbers", True), ("can you show me that grid thing", "show numbers", True),
                                 ("show numbers", "show grid", False), ("show the numbers in the grid", "show numbers", False)):  # fmt: skip
            await agent.hide_numbers()
            says(agent, said)
            assert (await agent.tool_act([line]))["ok"]
            assert bool(agent.board.grid) is grid, said

    live(check)
