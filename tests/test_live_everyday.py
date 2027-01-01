"""Everyday commands done on the computer: copy, undo, volume, songs, the
window in front, and apps by their name."""

from __future__ import annotations

import pytest
from test_live_clicks import NEWS, el
from test_live_grid import ear
from test_live_numbers import live

from glider import web_targets
from glider.instant import InstantError
from glider.live import everyday, misheard
from glider.live.agent import EAR_DID


@pytest.mark.parametrize(
    "said, lines",
    [
        ("Copy that.", ["press ctrl+c"]), ("paste", ["press ctrl+v"]), ("Undo", ["press ctrl+z"]),
        ("please redo that", ["press ctrl+y"]), ("Save this file.", ["press ctrl+s"]), ("select all", ["press ctrl+a"]),
        ("Zoom in", ["press ctrl+="]), ("press escape", ["press escape"]), ("show desktop", ["press win+d"]),
        ("volume up", ["press volumeup"] * 5), ("turn the volume down a little", ["press volumedown"] * 2),
        ("turn it up a lot", ["press volumeup"] * 15), ("unmute", ["press mute"]),
        ("Open Notepad.", ['open "Notepad"']), ("launch Spotify", ['open "Spotify"']),
        ("please open youtube.com", ['open "https://youtube.com"']), ("open downloads folder", ['open "downloads"']),
    ],
)  # fmt: skip
def test_everyday_words_are_understood(said, lines):
    assert everyday.command(said).lines == lines


@pytest.mark.parametrize(
    "said, kind",
    [
        ("Pause the music.", "play_pause"), ("resume the video", "play_pause"), ("next song", "next_song"),
        ("skip this track", "next_song"), ("previous song", "last_song"), ("Minimize", "minimize"),
        ("maximise this window", "maximize"),
    ],
)  # fmt: skip
def test_songs_and_windows_are_understood(said, kind):
    ask = everyday.command(said)
    assert ask.kind == kind and ask.lines == [] and ask.by_media != ask.by_window


def test_other_words_are_left_to_the_model():
    for said in ("save", "play", "pause", "cut it out", "copy the link", "undo the last three", "press enter", "enter",
                 "open the first video", "open the second result", "open the menu", "open it", "open a new tab",
                 "open Notepad and type hello", "close the window", "turn down the offer", "delete that", "next",
                 "minimize the risk", "show the desktop icons", "open my last email", "play the song", ""):  # fmt: skip
        assert everyday.command(said) is None, said


def test_done_here_once_and_the_model_does_not_repeat_it():
    async def check(s, agent):
        s.platform = "windows"
        await ear(agent, s)("Copy that.")
        assert s.ran == ["press ctrl+c"]
        assert (await agent.tool_act(["press ctrl+c"]))["note"] == EAR_DID and len(s.ran) == 1

    live(check)


def test_an_app_nobody_has_is_left_to_the_model():
    async def check(s, agent):
        s.platform = "windows"

        async def act(lines, **_):
            s.ran += lines
            return [f"{lines[-1]} (error: open_not_found)"]

        s.live_act = act
        await ear(agent, s)("Open YouTube.")
        assert s.ran == ['open "YouTube"'] and agent._ear_did is None and s.told == []

    live(check)


def test_a_button_on_the_page_by_that_name_is_no_app():
    async def check(s, agent):
        s.platform = "windows"
        hears = ear(agent, s)
        await hears("Open Calendar.")
        assert s.ran == [] and agent._ear_did is None
        await hears("Open Notepad.")
        assert s.ran == ['open "Notepad"']

    live(check, [*NEWS, el("link", "Calendar", 200, 500)])


class Hand:
    def __init__(self, works=True):
        self.did, self.works = [], works

    def media(self, key):
        self.did.append(key)

    def window(self, how):
        self.did.append(how)
        return self.works


@pytest.mark.parametrize("mode, did", [("drive", [0xB0, "minimize"]), ("dry-run", [])])
def test_songs_and_windows_need_control_of_the_real_screen(mode, did):
    async def check(s, agent):
        s.platform, s.mode, s.local = "windows", mode, False
        hand = agent.hand = Hand()
        hears = ear(agent, s)
        await hears("Next song.")
        await hears("Minimize this window.")
        assert hand.did == did and s.ran == [] and s.told == []

    live(check)


def test_a_window_that_stays_is_said():
    async def check(s, agent):
        s.platform, s.mode, s.local = "windows", "drive", False
        agent.hand = Hand(works=False)
        await ear(agent, s)("Maximize.")
        assert len(s.told) == 1 and "could not be changed" in s.told[0]

    live(check)


# ------------------------------------------------------- heard a little wrong
def test_which_names_can_be_one_name():
    for a, b in [("seddings", "Settings"), ("notpad", "Notepad"), ("git hub", "GitHub"), ("down lode", "download"),
                 ("download inboice", "Download invoice")]:  # fmt: skip
        assert misheard.name(a, b) is (a != "down lode"), a
    for a, b in [("subscribe", "Subscribed"), ("comment", "Comments"), ("mute", "Unmute"), ("sign in", "Sign on"),
                 ("invoice 24", "Invoice 25"), ("word", "ward"), ("import", "export"), ("", "x")]:  # fmt: skip
        assert not misheard.name(a, b), a
    assert misheard.only("seddings", ["Settings", "Share"]) == "Settings"
    assert misheard.only("seddings", ["Settings", "Setting"]) == "Settings"
    assert misheard.only("reply all", ["Reply", "Reply-all", "Reply all"]) is None


@pytest.mark.parametrize(
    "names, clicks",
    [(["Settings", "Share"], "settings"), (["Settings", "Zeddings"], None), (["Settings", "Settings"], None),
     (["Subscribed"], None)],
)  # fmt: skip
def test_a_button_heard_a_little_wrong_is_clicked_when_it_can_only_be_one(names, clicks):
    async def check(s, agent):
        asked = []

        async def control(req):
            asked.append(req.label)
            if req.label != "settings":
                raise InstantError("no such control")
            return "the target"

        agent.resolver.control_query = control
        req = web_targets.request("click the seddings button")
        if clicks is None:
            with pytest.raises(InstantError):
                await agent._control_named(req)
        else:
            assert await agent._control_named(req) == "the target"
        assert asked == ["seddings", *([clicks] if clicks else [])]

    live(check, [el("button", n, 200, 100 * i) for i, n in enumerate(names)])
