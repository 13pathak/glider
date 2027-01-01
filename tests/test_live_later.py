""" "Jump to refund policy", "wait for "Upload complete"", "after that, open
Notepad" and "scratch that"."""

from __future__ import annotations

import asyncio

import pytest
from test_live_grid import ear
from test_live_numbers import NEWS, el, live, says

from glider.live import jump, later
from glider.live.agent import EAR_DID


# ------------------------------------------------------------------ jump
@pytest.mark.parametrize(
    "said, words",
    [
        ("Jump to refund policy.", "refund policy"), ("jump to the pricing section", "pricing"),
        ("Please skip to the comments", "comments"), ("scroll down to installation", "installation"),
        ("go to the shipping section", "shipping"), ("take me to the part about returns", "returns"),
        ("find where it says free delivery", "free delivery"), ("find battery life on this page", "battery life"),
        ("Jump to “Early life”", "early life"), ("jump to chapter about whales", "whales"),
        ("jump to version 2.0", None), ("jump to the top", None), ("scroll to the bottom of the page", None),
        ("jump to the next tab", None), ("go to youtube.com", None), ("go to pricing", None), ("jump to page five", None),
        ("jump to the second video", None), ("jump", None), ("scroll down", None), ("jump to comments and click reply", None),
        ("find my keys", None), ("jump to it", None), ("", None),
    ],
)  # fmt: skip
def test_what_asks_for_words_on_the_page(said, words):
    assert jump.command(said) == (jump.Ask(words) if words else None)


def test_the_models_lines():
    assert jump.line('jump "Refund policy"') == jump.Ask("Refund policy") == jump.line("jump to @'Refund policy'")
    assert jump.line("jump down") is None and jump.line('jump ""') is None
    assert later.line('wait for "Upload complete" 600') == later.Wait("Upload complete", False, 600)
    assert later.line('wait until "Done"') == later.Wait("Done")
    assert later.line('wait gone "Loading" 99999'[:-1]) == later.Wait("Loading", True, later.MAX_WAIT_S)
    for other in ("wait 300", "wait", 'wait "Done"', 'type "wait for "x""', 'wait for ""'):
        assert later.line(other) is None, other


def page(s, places):
    """A page on Windows with `places` of each text."""
    s.platform, s.mode, s.local = "windows", "drive", False
    s.capabilities = {"ax.query", "ax.text", "ax.reveal"}
    s.asked = []

    async def reveal(words, place=1):
        s.asked.append((words, place))
        n = places.get(words)
        return n and (place - 1) % n + 1

    s.reveal_text = reveal


def test_said_again_it_goes_to_the_next_place():
    async def check(s, agent):
        page(s, {"returns": 2})
        hears = ear(agent, s)
        for _ in range(3):
            await hears("Jump to returns.")
        assert s.asked == [("returns", 1), ("returns", 2), ("returns", 3)] and s.ran == []
        assert agent._jumped[2] == 1 and agent._ear_did is not None
        assert (await agent.tool_act(['jump "returns"']))["note"] == EAR_DID
        agent._ear_did = None
        assert (await agent.tool_act(['jump "returns"']))["ok"] and s.asked[-1] == ("returns", 2)

    live(check)


@pytest.mark.parametrize("places", [{"returns": 0}, {}])
def test_words_that_are_not_there_are_left_to_the_model(places):
    async def check(s, agent):
        page(s, places)
        await ear(agent, s)("Jump to returns.")
        assert s.asked and agent._ear_did is None and s.told == []
        out = await agent.tool_act(['jump "returns"', "press enter"])
        assert not out["ok"] and s.ran == []

    live(check)


def test_a_client_that_cannot_jump_is_not_asked():
    async def check(s, agent):
        page(s, {"returns": 1})
        s.capabilities = {"ax.query", "ax.text"}
        await ear(agent, s)("Jump to returns.")
        assert s.asked == [] and agent._ear_did is None

    live(check)


# ------------------------------------------------------------------ wait
@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name in ("LOOK_S", "SLOW_LOOK_S", "SETTLE_S"):
        monkeypatch.setattr(later, name, 0.01)


async def until(true, s=3.0):
    for _ in range(int(s / 0.01)):
        if true():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not happen")


def sent(agent):
    told = []

    async def send(text):
        told.append(text)

    agent.backend.send_text = send
    return told


DONE = el("button", "Upload complete", 300, 300)
OTHER = el("button", "Publish", 300, 400)


def test_it_waits_and_then_does_the_rest_in_that_window_only():
    async def check(s, agent):
        front = [1, "Studio"]
        agent.later.window = lambda: tuple(front)
        says(agent, "when it says upload complete press end")
        out = await agent.tool_act(["press home", 'wait for "upload complete"', "press end"])
        assert out["ok"] and "Waiting" in out["note"] and s.ran == ["press home"]
        await asyncio.sleep(0.05)
        assert s.ran == ["press home"] and agent.later.wait
        front[0] = 2  # the user is somewhere else, and it shows there
        s.rows.append(dict(DONE))
        await asyncio.sleep(0.05)
        assert s.ran == ["press home"]
        front[:] = [1, "Studio, done"]
        await until(lambda: len(s.ran) == 2)
        assert s.ran == ["press home", "press end"] and agent.later.wait is None

    live(check)


def test_what_goes_must_stay_gone_on_the_same_tab():
    async def check(s, agent):
        front = [1, "Converter"]
        agent.later.window = lambda: tuple(front)
        s.rows.append(el("text", "Converting your file", 300, 300))
        assert (await agent.tool_act(['wait gone "converting"', "press end"]))["ok"]
        front[1], row = "Mail", s.rows.pop()
        await asyncio.sleep(0.08)
        assert s.ran == []
        s.rows.append(row)
        front[1] = "Converter"
        await asyncio.sleep(0.03)
        s.rows.pop()
        await until(lambda: s.ran == ["press end"])

    live(check)


def test_what_is_there_already_is_not_waited_for():
    async def check(s, agent):
        s.rows.append(dict(DONE))
        out = await agent.tool_act(['wait for "Upload complete"', "press end"])
        assert not out["ok"] and "already" in out["error"] and agent.later.wait is None
        out = await agent.tool_act(['wait gone "Processing"', "press end"])
        assert not out["ok"] and "not on the screen" in out["error"]
        agent.resolver.ax_query = lambda: asyncio.sleep(0)
        out = await agent.tool_act(['wait for "Ready"'])
        assert not out["ok"] and "cannot be read" in out["error"] and s.ran == []

    live(check)


def test_it_gives_up_and_says_so(monkeypatch):
    async def check(s, agent):
        out = await agent.tool_act(['wait for "Upload complete" 1', "press end"])
        assert out["ok"]
        await until(lambda: s.told, 4)
        assert "stopped waiting" in s.told[0] and s.ran == [] and agent.later.wait is None

    live(check)


@pytest.mark.parametrize("said, does", [("when it is done delete it", True), ("when it is done tell me", False)])
def test_a_click_that_cannot_be_undone_still_needs_the_users_word(said, does):
    async def check(s, agent):
        says(agent, said)
        s.rows.append(el("button", "Delete", 300, 400))
        assert (await agent.tool_act(['wait for "upload complete"', 'click @"Delete"']))["ok"]
        says(agent, "")
        s.rows.append(dict(DONE))
        told = sent(agent)
        await until(lambda: s.ran or told)
        assert bool(s.ran) is does and bool(told) is not does

    live(check, mode="never_ask")


@pytest.mark.parametrize("how", ["stop", "line", "said"])
def test_waiting_ends_when_the_user_says_so(how):
    async def check(s, agent):
        assert (await agent.tool_act(['wait for "upload complete"', "press end"]))["ok"]
        if how == "stop":
            await s.stop()
        elif how == "line":
            assert (await agent.tool_act(["stop waiting"]))["ok"]
        else:
            await ear(agent, s)("Scratch that.")
            assert "No longer waiting" in s.told[-1] and agent._ear_did is not None
        s.rows.append(dict(DONE))
        await asyncio.sleep(0.08)
        assert s.ran == [] and agent.later.wait is None

    live(check)


# ------------------------------------------------------------- after that
@pytest.mark.parametrize(
    "said, rest",
    [
        ("After that, open Notepad.", "open Notepad."), ("then scroll down", "scroll down"),
        ("When that's done, click Publish", "click Publish"), ("once it is finished go back", "go back"),
        ("and after that copy that", "copy that"), ("as soon as you're done mute the sound", "mute the sound"),
        ("open Notepad after that", None), ("then", None), ("after that", None), ("when it rains it pours", None),
    ],
)  # fmt: skip
def test_what_is_said_to_come_next(said, rest):
    assert later.after(said) == rest


def test_scratch_that_is_a_whole_utterance():
    for said in ("Scratch that.", "never mind", "no, cancel that", "forget the last one", "stop waiting"):
        assert later.drops(said), said
    for said in ("cancel", "scratch", "cancel that order", "skip the song", "stop"):
        assert not later.drops(said), said


def test_after_that_waits_its_turn_and_scratch_that_takes_the_last_back():
    async def check(s, agent):
        s.platform = "windows"
        told, hears = sent(agent), ear(agent, s)
        assert (await agent.tool_act(['wait for "upload complete"', "press end"]))["ok"]
        await hears("After that, undo that.")
        await hears("Then tell Ann it is ready.")
        await hears("After that, paste it.")
        await hears("Scratch that.")
        assert s.ran == [] and agent.later.jobs == ["undo that.", "tell Ann it is ready."]
        assert s.told[:1] == ["Next: undo that."] and s.told[-1] == "Dropped: paste it."
        s.rows.append(dict(DONE))
        await until(lambda: told)
        assert s.ran == ["press end", "press ctrl+z"]
        assert len(told) == 1 and told[0].endswith("tell Ann it is ready.")

    live(check)


def test_with_nothing_to_wait_for_it_is_done_at_once():
    async def check(s, agent):
        s.platform = "windows"
        hears = ear(agent, s)
        await hears("After that, undo that.")
        assert s.ran == ["press ctrl+z"] and s.told == []
        await hears("Scratch that.")  # nothing waits: the model's
        assert agent._ear_did < agent.ear.started_t
        assert NEWS

    live(check)
