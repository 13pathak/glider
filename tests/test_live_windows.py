"""Windows and browser tabs by name: "switch to Word", "close the YouTube tab"."""

from __future__ import annotations

import sys

import pytest
from test_live_clicks import NEWS, el
from test_live_grid import ear
from test_live_numbers import live

from glider.live import windows
from glider.live.agent import EAR_DID
from glider.live.windows import Ask, Open

REPORT = Open("Report - Word", 1, "WINWORD")
LETTER = Open("Letter - Word", 2, "WINWORD")
GMAIL = Open("Inbox (3) - Gmail - Google Chrome", 3, "chrome", front=True)
DOCS = Open("Word of the day - Google Chrome", 4, "chrome")
NOTES = Open("plan.txt - Notepad", 5, "Notepad")
CALC = Open("Calculator", 6, "ApplicationFrameHost")
CHAT = Open("WhatsApp", 7, "WhatsApp.Root")


@pytest.mark.parametrize(
    "said, ask",
    [
        ("Switch to Word.", Ask("word")), ("please switch back to Chrome", Ask("chrome")),
        ("go to the report window", Ask("report", "window")), ("Go to the Gmail tab.", Ask("gmail", "tab")),
        ("open the Gmail tab", Ask("gmail", "tab")), ("switch to the Spotify app", Ask("spotify", "window")),
        ("Close the YouTube tab", Ask("youtube", "tab", True)), ("close Notepad", Ask("notepad", "", True)),
        ("Quit Spotify.", Ask("spotify", "", True)), ("switch to report v1.2", Ask("report v1.2")),
    ],
)  # fmt: skip
def test_names_are_understood(said, ask):
    assert windows.command(said) == ask


def test_other_words_are_left_to_the_model():
    for said in ("close", "close it", "close this window", "close the window", "close this tab", "close the tab",
                 "close the other tabs", "close all tabs", "switch to the next tab", "switch to tab 12", "go to YouTube",
                 "switch to the other window", "switch desktop", "switch to Word and type hello", "open Word",
                 "close the first tab", "don't close Word", "close the tab with the video", "close the app", ""):  # fmt: skip
        assert windows.command(said) is None, said


@pytest.mark.parametrize(
    "said, of, found",
    [
        ("switch to word", [GMAIL, REPORT, DOCS], [REPORT]),  # a program before a title
        ("switch to word", [REPORT, LETTER], [REPORT, LETTER]),
        ("switch to chrome", [GMAIL, DOCS], [DOCS]),  # in front already: the other one
        ("switch to chrome", [GMAIL, REPORT], [GMAIL]),
        ("go to the letter window", [REPORT, LETTER], [LETTER]),
        ("go to the gmail tab", [REPORT, DOCS, GMAIL], [GMAIL]),  # the browser shows it
        ("go to the report tab", [REPORT], []),
        ("switch to note pad", [NOTES], [NOTES]), ("switch to whats app", [CHAT], [CHAT]),
        ("switch to whatsapp", [CHAT], [CHAT]), ("switch to the browser", [GMAIL, REPORT], [GMAIL]),
        ("switch to calcolator", [CALC, NOTES], [CALC]),  # heard a little wrong
        ("close calcolator", [CALC, NOTES], []), ("close calculator", [CALC, NOTES], [CALC]),
        ("close report", [REPORT], []),  # may be something on the page
        ("close the report window", [REPORT, LETTER], [REPORT]),
        ("close the gmail window", [GMAIL], []),  # its other tabs would go too
        ("close chrome", [GMAIL, REPORT], [GMAIL]),
    ],
)  # fmt: skip
def test_which_window_a_name_means(said, of, found):
    assert windows.find(windows.command(said), of, []) == found


def test_which_one_is_picked():
    for said, n in {"Two.": 2, "to": 2, "the second one": 2, "number one": 1, "three": None, "no": None}.items():
        assert windows.choice(said, 2) == n, said


def test_the_question_fits_beside_the_pointer():
    many = [Open(f"{i} {'long title ' * 9}", i) for i in range(1, 6)]
    assert len(windows.question(Ask("long", close=True), many[:4])) <= 220
    assert windows.question(Ask("long"), many).startswith("5 windows have that name")


class Hand:
    def __init__(self, *of, works=True, closes=True):
        self.of, self.did, self.works, self.closes = list(of), [], works, closes

    def windows(self):
        return list(self.of)

    def show(self, handle):
        self.did.append(("show", handle))
        return self.works

    def close(self, handle):
        self.did.append(("close", handle))

    def closed(self, handle):
        return self.closes


def pc(check, rows=NEWS, hand=None, mode="never_ask"):
    async def run(s, agent):
        s.platform, s.mode, s.local = "windows", "drive", False
        agent.window_hand = hand or Hand()
        await check(s, agent, ear(agent, s), agent.window_hand)

    live(run, rows, mode=mode)


def test_a_window_comes_to_the_front_and_the_model_does_not_do_it_again():
    async def check(s, agent, hears, hand):
        await hears("Switch to Word.")
        assert hand.did == [("show", 1)] and s.ran == [] and s.told == []
        assert (await agent.tool_act(['switch to "Word"']))["note"] == EAR_DID
        assert hand.did == [("show", 1)]

    pc(check, hand=Hand(GMAIL, REPORT))


def test_it_asks_which_of_two():
    async def check(s, agent, hears, hand):
        await hears("Switch to Word.")
        assert hand.did == [] and "1: Report - Word" in s.told[0] and "2: Letter - Word" in s.told[0]
        assert (await agent.tool_act(['click @"Word"']))["note"] == EAR_DID
        await hears("Two.")
        assert hand.did == [("show", 2)] and len(s.told) == 1
        await hears("one")  # it was the answer to nothing
        assert len(hand.did) == 1
        await hears("close word")
        hand.of.pop()
        await hears("two")
        assert len(hand.did) == 1 and "changed" in s.told[-1]

    pc(check, hand=Hand(REPORT, LETTER))


def test_the_question_is_over_after_other_words():
    async def check(s, agent, hears, hand):
        await hears("Close Word.")
        await hears("what is the weather")
        await hears("two")
        assert hand.did == []

    pc(check, hand=Hand(REPORT, LETTER))


def test_a_name_nothing_open_has_is_the_models():
    async def check(s, agent, hears, hand):
        for said in ("Switch to Excel.", "Close Excel", "go to the Gmail tab"):
            await hears(said)
        assert hand.did == [] and s.told == [] and agent._ear_did is None
        out = await agent.tool_act(['switch to "Excel"'])
        assert not out["ok"] and "nothing open" in out["error"]
        assert (await agent.tool_act(['switch to "Report"']))["ok"] and hand.did == [("show", 1)]

    pc(check, hand=Hand(REPORT))


def test_a_button_of_that_name_is_no_window():
    async def check(s, agent, hears, hand):
        await hears("Switch to Report")
        assert hand.did == [] and agent._ear_did is None

    pc(check, [*NEWS, el("button", "Report", 200, 500)], Hand(REPORT))


@pytest.mark.parametrize("mode, did, ran", [("never_ask", [("show", 1), ("close", 1)], []),
                                            ("smooth", [("show", 1)], ["press alt+f4"])])  # fmt: skip
def test_closing_a_window_follows_the_safety_check(mode, did, ran):
    async def check(s, agent, hears, hand):
        await hears("Close Word.")
        assert hand.did == did and s.ran == ran and s.told == []

    pc(check, hand=Hand(REPORT), mode=mode)


def test_what_did_not_happen_is_said():
    async def check(s, agent, hears, hand):
        await hears("Close Word.")
        assert "still open" in s.told[-1]
        hand.works = False
        await hears("Switch to Word.")
        assert "in front" in s.told[-1] and len(s.told) == 2

    pc(check, hand=Hand(REPORT, closes=False))


def test_only_on_the_real_screen():
    async def check(s, agent, hears, hand):
        s.mode = "dry-run"
        await hears("Switch to Word.")
        await hears("Close Word.")
        assert hand.did == []

    pc(check, hand=Hand(REPORT))


# ---------------------------------------------------------------------- tabs
def tab(title, x, y=5):
    return el("tab", title, x, y, 180, 30)


TABS = [*NEWS, tab("Inbox - Gmail", 0), tab("Cats - YouTube", 200), tab("Dogs - YouTube", 400)]


def closing(s):
    """A browser that does what it is told."""
    act = s.live_act

    async def done(lines, **kw):
        out = await act(lines, **kw)
        if lines[-1].endswith("middle"):
            x = int(lines[-1].split()[1])
            s.rows[:] = [r for r in s.rows if r["role"] != "tab" or not r["x"] <= x < r["x"] + r["w"]]
        return out

    s.live_act = done


def test_a_tab_is_gone_to_and_closed():
    async def check(s, agent, hears, hand):
        closing(s)
        await hears("Go to the Gmail tab.")
        await hears("Close the cats tab")
        assert s.ran == ["click 90 20", "click 290 20 middle"] and s.told == []
        await hears("switch to YouTube")
        assert s.ran[-1] == "click 490 20"

    pc(check, TABS)


def test_it_asks_which_tab():
    async def check(s, agent, hears, hand):
        closing(s)
        await hears("Close the YouTube tab.")
        assert s.ran == [] and "Close which" in s.told[0] and "2: Dogs - YouTube" in s.told[0]
        await hears("the second one")
        assert s.ran == ["click 490 20 middle"] and len(s.told) == 1

    pc(check, TABS)


def test_closing_a_tab_asks_first_unless_never_ask_is_on():
    async def check(s, agent, hears, hand):
        await hears("Close the Gmail tab")
        assert s.ran == ["click 90 20", "press ctrl+w"] and "still open" in s.told[0]

    pc(check, TABS, mode="smooth")


def test_a_tab_on_the_page_is_not_the_browsers():
    async def check(s, agent, hears, hand):
        await hears("Close the videos tab")
        await hears("Go to the videos tab")
        assert s.ran == [] and agent._ear_did is None

    pc(check, [*TABS, tab("Videos", 300, 300)])


def test_titles_stay_out_of_the_report():
    async def check(s, agent, hears, hand):
        logged = []
        agent._log_here = lambda event, ok, by, started, **kw: logged.append((event, kw))
        await hears("Switch to Word.")
        await hears("two")
        assert logged == [("live_window", {"kind": "asked"}), ("live_window", {"kind": "switch"})]

    pc(check, hand=Hand(REPORT, LETTER))


@pytest.mark.skipif(sys.platform != "win32", reason="reads the list of windows from Windows")
def test_windows_answers():
    """Only reads: nothing is moved, and no title is shown."""
    hand = windows.hand()
    assert all(w.handle and w.title for w in hand.windows())
    assert hand.closed(0)
