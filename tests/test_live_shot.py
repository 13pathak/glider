"""Screenshots by voice: the whole screen, or a part of a page."""

from __future__ import annotations

import re
import sys
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw
from test_live_numbers import live

from glider.live import shot
from glider.live.agent import EAR_DID, SHOT_SAVED, act_lines
from glider.live.shot import CURSOR, Ask, command, line, part


@pytest.mark.parametrize(
    "said",
    ["Take a screenshot.", "Take a screen shot", "screenshot", "Take screenshot please", "Glider, take a screenshot now",
     "take a full screenshot", "take a screenshot of the whole screen", "Take another screenshot.", "Capture the screen",
     "take a snapshot of my screen", "Can you take a screenshot?"],
)  # fmt: skip
def test_a_screenshot_is_asked_for_in_many_ways(said):
    assert command(said) == Ask()


def test_other_words_are_no_screenshot():
    # A part is the model's: it can read the words off the screen.
    for said in ("take a screenshot from here to the end", "open the screenshot", "screenshot folder", "show my screenshots",
                 "delete the screenshot", "take a picture of my dog", "capture", "take", "take a screenshot and send it"):  # fmt: skip
        assert command(said) is None, said


def test_the_models_lines():
    assert line("screenshot") == line("take screenshot") == Ask()
    want = Ask(CURSOR, "Dr Smith said")
    for text in (
        'screenshot from cursor to "Dr Smith said"',
        'screenshot from here to "Dr Smith said"',
        'screenshot from there to @"Dr Smith said"',
        'screenshot from the mouse pointer to "Dr Smith said"',
        'screenshot to "Dr Smith said"',
        "screenshot from cursor to 'Dr Smith said'",
        "screenshot from cursor to \u201cDr Smith said\u201d",
    ):
        assert line(text) == want, text
    assert line('screenshot from "In 2026" to "said."') == Ask("In 2026", "said.")
    assert line("screenshot from 'In 2026' to 'it's here'") == Ask("In 2026", "it's here")
    assert line(want.line) == want
    for text in ('click @"screenshot"', 'screenshot from "In 2026"', "screenshots", 'type "screenshot"'):
        assert line(text) is None, text


W, H = 1920, 1080
COLUMN, SIDE = (600, 1240), (1300, 1600)


def page() -> Image.Image:
    """An article 640 px wide with something beside it on both sides. Lines
    of 22 px letters every 40 px, from 100 on."""
    img = Image.new("RGB", (W, H), (250, 250, 248))
    d = ImageDraw.Draw(img)
    d.rectangle((40, 90, 300, 1000), fill=(30, 60, 90))
    d.rectangle((*(SIDE[0], 90), *(SIDE[1], 1000)), fill=(200, 60, 90))
    for n in range(20):
        x, y = COLUMN[0], 100 + 40 * n
        end = COLUMN[1] - (n * 37) % 160  # ragged on the right
        while x < end:
            word = min(30 + (x * 7 + n) % 60, end - x)
            d.rectangle((x, y, x + word, y + 22), fill=(20, 20, 20))
            x += word + 9
    return img


def test_a_part_keeps_its_lines_whole_and_leaves_the_rest_out():
    img = page()
    # From a point in the middle of line 3 to words in the middle of line 9.
    box = part(img, (900, 231, 900, 231), (800, 460, 930, 482))
    assert 580 <= box[0] <= 600 and 1239 <= box[2] <= 1262, box
    assert 205 <= box[1] <= 220 and 482 <= box[3] <= 499, box  # lines 3 to 9, no other
    # The other way round, and an end between two lines.
    assert part(img, (800, 460, 930, 482), (900, 231, 900, 231))[0] == box[0]
    up = part(img, (900, 210, 900, 210), (800, 460, 930, 482))
    assert 198 <= up[1] <= 212, up
    # Inside a picture there is no empty line to go up to.
    assert part(img, (1400, 500, 1400, 500), (1400, 700, 1500, 720))[1] >= 480


def test_a_part_of_one_line_and_at_the_edges():
    img = page()
    box = part(img, (700, 111, 700, 111), (900, 100, 950, 122))
    assert box[1] < 100 and 122 < box[3] < 140 and box[0] < 600
    box = part(Image.new("RGB", (W, H)), (0, 0, 0, 0), (W, H, W, H))
    assert box[0] >= 0 and box[1] >= 0 and box[2] <= W and box[3] <= H and box[0] < box[2] and box[1] < box[3]


def on_screen(monkeypatch, tmp_path, s, words=None, mouse=(900, 231)):
    """This session on a Windows screen that shows `page`."""
    taken = SimpleNamespace(copied=[], rects=[])

    def grab(rect):
        taken.rects.append(rect)
        return page()

    async def text_spots(text, *, deselect=False):
        return [[r] for r in (words or {}).get(text, [])], False

    s.platform, s.takes_shots, s.text_spots = "windows", lambda: True, text_spots
    s.display_rect = lambda frame: (0, 0, W, H)
    monkeypatch.setattr(shot, "grab", grab)
    monkeypatch.setattr(shot, "folder", lambda: tmp_path / "Screenshots")
    monkeypatch.setattr(shot, "copy", lambda img: taken.copied.append(img.size) or True)
    monkeypatch.setattr(shot, "cursor", lambda: mouse)
    taken.files = lambda: sorted((tmp_path / "Screenshots").glob("*.png"))
    return taken


def test_take_a_screenshot_is_done_here_once(monkeypatch, tmp_path):
    async def check(s, agent):
        t = on_screen(monkeypatch, tmp_path, s)
        agent.ear = SimpleNamespace(started_t=s.clock.now())
        await agent._heard_here("Take a screenshot.", s.clock.now())
        assert len(t.files()) == 1 and t.copied == [(W, H)] and s.told == [SHOT_SAVED]
        assert re.fullmatch(r"Screenshot \d{4}-\d\d-\d\d \d{6}\.png", t.files()[0].name)
        assert Image.open(t.files()[0]).size == (W, H) and not s.ran
        assert (await agent.tool_act(["screenshot"]))["note"] == EAR_DID
        assert len(t.files()) == 1
        # Again at once: another file, nothing written over.
        await agent._heard_here("Take another screenshot", s.clock.now())
        assert len(t.files()) == 2

    live(check)


def test_the_model_takes_a_part_of_the_page(monkeypatch, tmp_path):
    async def check(s, agent):
        frame = s.ring.newest()
        kx, ky = frame.width / W, frame.height / H
        at = lambda x, y, w, h: [x * kx, y * ky, w * kx, h * ky]  # noqa: E731
        # "Smith said" stands above the cursor too: the one below is meant.
        words = {"Smith said": [at(700, 140, 90, 22), at(800, 460, 130, 22)], "In 2026": [at(600, 100, 80, 22)]}
        t = on_screen(monkeypatch, tmp_path, s, words)
        out = await agent.tool_act(['screenshot from there to "Smith said"'])
        assert out["ok"] and "saved as Screenshot" in out["done"][0], out
        w, h = Image.open(t.files()[0]).size
        assert 640 <= w <= 690 and 270 <= h <= 300 and t.copied == [(w, h)]
        assert s.told == [SHOT_SAVED]
        out = await agent.tool_act(['screenshot from "In 2026" to "Smith said"'])
        assert out["ok"] and len(t.files()) == 2

    live(check)


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_a_line_written_as_the_whole_call_is_done():
    """23 Dec 2026: three calls in a row like the first, 5 s."""
    want = ['screenshot from cursor to "2027 will unfold"']
    for sent in (
        ["act(['screenshot from cursor to \"2027 will unfold\"'])"],
        ['act(["screenshot from cursor to \\"2027 will unfold\\""])'],
        "act(['screenshot from cursor to \"2027 will unfold\"'])",
        ["act('screenshot from cursor to \"2027 will unfold\"')"],
        want,
    ):
        assert act_lines(sent) == want, sent
    assert act_lines(["act(['screenshot to \"it's here\"'])"]) == ['screenshot to "it\'s here"']
    assert act_lines(['act(["show numbers", "wait 300"])', "", "press enter"]) == [
        "show numbers",
        "wait 300",
        "press enter",
    ]
    for text in ('type "act([1])"', "scroll down", 'type "a"\npress enter'):  # not one
        assert act_lines(text) == text.splitlines()
    assert act_lines(None) == act_lines([]) == []


def test_windows_says_where_the_mouse_and_the_folder_are():
    at = shot.cursor()  # None on a locked or missing desktop
    assert at is None or len(at) == 2 and all(isinstance(v, int) for v in at)
    assert shot.folder().is_absolute()


def test_what_cannot_be_taken_is_said(monkeypatch, tmp_path):
    async def check(s, agent):
        t = on_screen(monkeypatch, tmp_path, s, {}, mouse=(5000, 10))
        out = await agent.tool_act(['screenshot from "nowhere" to "at all"'])
        assert not out["ok"] and "does not show on the screen" in out["error"]
        out = await agent.tool_act(['screenshot to "at all"'])
        assert not out["ok"] and "mouse is not on this screen" in out["error"]

        def refuse(rect):
            raise OSError("no")

        monkeypatch.setattr(shot, "grab", refuse)
        await agent._heard_here("take a screenshot", s.clock.now())
        assert "not saved" in s.told[-1] and not t.files()
        # One app only is shared: the rest of the screen is not Glider's.
        s.takes_shots = lambda: False
        assert "whole screen" in (await agent.tool_act(["screenshot"]))["error"]

    live(check)


def test_where_a_screenshot_is_allowed():
    from test_live_agent_refs import _session

    s = _session()
    s.platform, s.mode, s.local, s.target_app, s.capture_mode = "windows", "drive", False, None, "screen"
    assert s.takes_shots()
    s.target_app, s.capture_mode = "notepad", "app"
    assert not s.takes_shots()
    s.target_app, s.mode = None, "dry-run"
    assert not s.takes_shots()
    s.displays = {1: {"id": 1, "origin": [-1920, 0], "width_pt": 1920, "height_pt": 1080}}
    assert s.display_rect(SimpleNamespace(meta={"display": 1})) == (-1920, 0, 0, 1080)
    assert s.display_rect(SimpleNamespace(meta={"display": 1, "region": [0, 0, 9, 9]})) is None
    assert s.display_rect(SimpleNamespace(meta={"display": 2})) is None
