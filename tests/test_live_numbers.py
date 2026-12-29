""" "Show numbers", numbers on look-alikes, and what Never ask still asks."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from test_live_agent_refs import _jpeg, _session
from test_live_clicks import FILES, NEWS, Grounder, el, resolver

from glider.live import numbers
from glider.live.agent import EAR_DID
from glider.live.base import LiveEvent
from glider.live.ear import RATE, Ear
from glider.live.numbers import Command, command, labels, line, meant
from glider.live.said import unsaid, unsaid_key
from glider.types import Frame


# ------------------------------------------------------------------ words
@pytest.mark.parametrize(
    "said, n",
    [
        ("Seven.", 7), ("number 12", 12), ("Won?", 1), ("Nein?", 9), ("Eat?", 8), ("82?", 82), ("twenty-one", 21),
        ("one hundred and four", 104), ("the number five please", 5), ("click seven", 7),
        ("fifty", 15), ("For tea?", 14), ("130", 113),
        ("Click one seventy nine.", 179), ("click one ninety four", 194), ("two fifteen", 215), ("one fifty", 115),
    ],
)  # fmt: skip
def test_a_number_is_understood_as_it_is_heard(said, n):
    assert command(said) == Command("pick", n)
    assert command(said, shown=False) is None  # only while numbers are on screen


def test_numbers_that_sound_alike_are_never_both_on_screen():
    shown = set(labels(260))
    assert len(shown) == 260
    for teen in range(13, 20):
        for base in (0, 100, 200):
            assert teen + base in shown and (teen - 10) * 10 + base not in shown
            assert meant((teen - 10) * 10 + base) == teen + base


def test_other_words_are_not_numbers():
    for said in ("for the second one", "click subscribe", "two two", "seven hundred", "select this text", ""):
        assert command(said) is None
    assert command("show me the numbers", shown=False) == command("Numbers.", shown=False) == Command("show")
    # With numbers there it may be "hide numbers": the PC lost the first word of both.
    assert command("Numbers.") is None and command("numbers", always=True) is None
    assert command("Show numbers.") == command("numbers", grid=True) == Command("show")
    assert command("hide numbers", shown=False).kind == command("never mind").kind == "hide"
    # As the speech model on the user's PC wrote "show numbers" and "hide numbers".
    for heard in ("Sure numbers.", "Short numbers."):
        assert command(heard, shown=False) == command(heard) == Command("show"), heard
    assert command("High numbers.") == Command("hide") and command("High numbers.", shown=False) is None
    for said in ("sure", "sure, the numbers are good", "high numbers of people", "one and seventy nine", "ten seventy"):
        assert command(said) is None and command(said, shown=False) is None, said
    assert command("cancel", shown=False) is None
    assert command("double click 3").verb == "double" and command("right-click seven").verb == "rightclick"
    # The model's lines: a position and a key stay what they are.
    assert line("click number 7") == line("click 7") == Command("pick", 7)
    for other in ("click 640 320", "press 7", "click #7", "click @t7", 'type "7"', "wait 300", "click Room 12"):
        assert line(other) is None, other


# ------------------------------------------------------------------ on screen
def live(check, rows=NEWS, mode="smooth", numbered=True):
    async def run():
        s = _session()
        s.ran, s.drawn, s.told, s.rows = [], [], [], [dict(r) for r in rows]
        s.safety_check = mode
        s.shows_numbers = lambda: numbered
        emit = s.emit

        async def watched(kind, **data):
            if kind == "ink.draw" and data["shape"] == "numbers":
                s.drawn.append(data["params"]["marks"])
            if kind == "say":
                s.told.append(data["text"])
            await emit(kind, **data)

        async def act(lines, *, control=None, text_drag=None):
            s.ran.append(lines[-1])
            return [f"{lines[-1]} (ok)"]

        async def clickable():
            return [dict(r) for r in s.rows if r["role"] in ("button", "link", "field")]

        s.emit, s.live_act, s.clickable = watched, act, clickable
        await s.live_start()
        try:
            r = resolver(s.rows, Grounder())
            r.ax_query = lambda: _now(s)
            r.ax_search = None
            s.live.resolver = r
            await check(s, s.live)
        finally:
            await s.live_stop()

    asyncio.run(run())


async def _now(s):
    return [dict(r) for r in s.rows]


def says(agent, text):
    """The user speaks, as the live model reports it."""
    agent._said, agent._heard, agent.user_text, agent._ear_text = [], text, text, ""
    agent._turns += 1
    agent._last_act = None


def test_show_numbers_then_a_number_clicks_that_control():
    async def check(s, agent):
        out = await agent.tool_act(["show numbers"])
        assert out["ok"] and "4 are on screen" in out["done"][0]
        assert s.drawn[-1][0] == [1, 200, 50, 600, 30] and [m[0] for m in s.drawn[-1]] == [1, 2, 3, 4]
        says(agent, "three")
        out = await agent.tool_act(["click number 3"])
        assert out["ok"] and s.ran == ["click 350 315"]
        assert s.drawn[-1] == [] and agent.board is None  # and they go
        out = await agent.tool_act(["click number 2"])
        assert not out["ok"] and "no numbers are on screen" in out["error"] and len(s.ran) == 1

    live(check)


def test_a_number_follows_its_control_or_says_it_is_gone():
    async def check(s, agent):
        await agent.tool_act(["show numbers"])
        s.rows[2]["y"] += 100  # moved, and still the only one with its name
        says(agent, "two")
        assert (await agent.tool_act(["click 2"]))["ok"] and s.ran == ["click 350 315"]
        await agent.tool_act(["show numbers"])
        del s.rows[2]
        says(agent, "two")
        out = await agent.tool_act(["click 2"])
        assert not out["ok"] and "no longer where" in out["error"] and len(s.ran) == 1

    live(check)


def test_numbers_leave_with_their_controls():
    async def check(s, agent):
        await agent.tool_act(["show numbers"])
        gone = s.rows.pop()
        s.ring.push(Frame(_jpeg(), 1280, 831, s.clock.now(), changed=True))
        await asyncio.sleep(0.7)
        assert gone["title"] == "Subscribe now" and len(s.drawn[-1]) == 3 and agent.board
        s.rows[:] = [el("button", "Another page", 5, 5)]
        s.ring.push(Frame(_jpeg(), 1280, 831, s.clock.now(), changed=True))
        await asyncio.sleep(0.7)
        assert s.drawn[-1] == [] and agent.board is None

    live(check)


def test_look_alikes_get_numbers_and_the_model_is_told_which_is_which():
    async def check(s, agent):
        says(agent, "click download")
        out = await agent.tool_act(['click @"Download"'])
        assert not out["ok"] and "button 'Download' (Invoice 24), number 2" in out["error"]
        assert "ask which number" in out["error"]
        assert [m[:2] for m in s.drawn[-1]] == [[1, 800], [2, 800], [3, 800]]
        await agent._heard_here("two", s.clock.now())
        assert s.ran == ["click 850 275"] and s.drawn[-1] == []

    live(check, FILES)


def test_likes_are_picked_by_number_only():
    rows = [*NEWS[:2], el("text", "Ann: hello", 100, 180, 300), el("button", "3 Likes. Like", 100, 220)]
    rows += [el("text", "Bob: news", 100, 480, 300), el("button", "9 Likes. Like", 100, 520)]

    async def check(s, agent):
        says(agent, "like the post by @bob")
        out = await agent.tool_act(['click @"Like button"'])
        assert not out["ok"] and "@t" not in out["error"] and "2 (Bob: news)" in out["error"]
        await agent._heard_here("Two.", s.clock.now())
        assert s.ran == ["click 150 535"]

    live(check, rows)


def test_a_client_that_cannot_show_numbers_is_not_asked_to():
    async def check(s, agent):
        out = await agent.tool_act(["show numbers"])
        assert not out["ok"] and "cannot show numbers" in out["error"]
        out = await agent.tool_act(['click @"Download"'])
        assert "number" not in out["error"].replace("numbers", "") and not s.drawn

    live(check, FILES, numbered=False)


# ------------------------------------------------------------------ heard here
def test_a_number_heard_here_is_clicked_once():
    """The model hears "seven" too, and calls act a second later."""

    async def check(s, agent):
        t = s.clock.now()
        agent.ear = SimpleNamespace(started_t=t)
        await agent._heard_here("Show numbers.", t)
        assert (await agent.tool_act(["show numbers"]))["note"] == EAR_DID
        assert len(s.drawn) == 1
        agent.ear.started_t = t = s.clock.now()
        await agent._heard_here("Four.", t)
        assert s.ran == ["click 1060 135"]
        for late in ("click number 4", 'click @"Subscribe now"'):
            out = await agent.tool_act([late])
            assert out["ok"] and out["note"] == EAR_DID and len(s.ran) == 1
        # The user speaks again: the model acts as usual.
        agent.ear.started_t = s.clock.now() + 0.01
        assert (await agent.tool_act(['click @"Subscribe now"']))["ok"] and len(s.ran) == 2

    live(check)


def test_a_number_that_is_not_there_is_said_and_left_to_the_model():
    async def check(s, agent):
        agent.ear = SimpleNamespace(started_t=s.clock.now())
        await agent._heard_here("show numbers", s.clock.now())
        agent.ear.starts = 1  # as `Ear` counts each time the user speaks
        await agent._heard_here("eighty two", s.clock.now())
        assert not s.ran and "No control has the number 82" in s.told[-1]
        assert (await agent.tool_act(["click number 2"]))["ok"] and len(s.ran) == 1

    live(check)


def test_the_model_hides_numbers_only_when_asked():
    """23 Dec 2026: it showed them, and hid them a second later, unasked."""

    async def check(s, agent):
        says(agent, "Show numbers.")
        await agent.tool_act(["show numbers"])
        out = await agent.tool_act(["hide numbers"])
        assert out["ok"] and "did not ask" in out["done"][0] and agent.board and len(s.drawn) == 1
        says(agent, "What does this page say?")
        assert "did not ask" in (await agent.tool_act(["hide numbers"]))["done"][0] and agent.board
        says(agent, "Number three.")
        assert (await agent.tool_act(["click number 3"]))["ok"] and s.ran == ["click 350 315"]
        for words in ("Take those numbers away", "get rid of them", ""):  # "": no transcript came
            await agent.tool_act(["show numbers"])
            says(agent, words)
            assert (await agent.tool_act(["hide numbers"]))["ok"] and agent.board is None, words

    live(check)


def test_a_number_is_the_one_the_user_read():
    """23 Dec 2026: "click 76" made the model show numbers again, then click
    76. Had the page changed, that was another control."""

    async def check(s, agent):
        agent.ear = SimpleNamespace(started_t=s.clock.now(), starts=1)
        await agent._heard_here("Show numbers.", s.clock.now())
        assert s.drawn[-1][2][0] == 3
        s.rows.insert(0, el("button", "New at the top", 5, 5))  # every number would move by one
        # The user speaks again, and this time only the model understands it.
        agent.ear.started_t, agent.ear.starts = s.clock.now() + 0.01, 2
        says(agent, "Click three.")
        out = await agent.tool_act(["show numbers"])
        assert out["ok"] and "on screen already" in out["done"][0] and len(s.drawn) == 1
        out = await agent.tool_act(["click number 3"])
        assert out["ok"] and s.ran == ["click 350 315"]
        # Shown by the model just now: the user cannot have read them.
        says(agent, "Click four.")
        out = await agent.tool_act(["show numbers", "click number 4"])
        assert not out["ok"] and "say that number themselves" in out["error"] and len(s.ran) == 1 and agent.board
        # Asked for again, they are numbered anew.
        drawn = len(s.drawn)
        says(agent, "Show the numbers again.")
        assert "are on screen: wait" in (await agent.tool_act(["show numbers"]))["done"][0] and len(s.drawn) > drawn

    live(check)


def test_what_is_done_here_needs_no_answer():
    """23 Dec 2026: "I am not able to see the numbers", after the click."""

    async def check(s, agent):
        t = s.clock.now()
        shown, emit = [], s.emit

        async def watched(kind, **data):
            if kind == "live.transcript" and data["role"] == "agent":
                shown.append(data["text"])
            await emit(kind, **data)

        async def answers(text):
            for ev in (LiveEvent("transcript_out", text=text), LiveEvent("turn_complete")):
                await agent._on_event(ev)

        s.emit = watched
        agent.ear = SimpleNamespace(started_t=t, starts=1)
        await agent._heard_here("Show numbers.", t)
        await answers("I am not able to see the numbers.")
        await agent.tool_say("I cannot see any numbers.")
        assert not shown and not s.told
        # Not done here: its answers and questions show.
        agent.ear.started_t = s.clock.now() + 0.01
        await agent._heard_here("Which one is the cheapest?", agent.ear.started_t)
        await answers("Which list do you mean?")
        await agent.tool_say("Two lists show.")
        assert shown[-1] == "Which list do you mean?" and s.told == ["Two lists show."]
        # Heard here but not done: the model may say why.
        await agent._heard_here("eighty two", agent.ear.started_t)
        await answers("There is no 82.")
        assert shown[-1] == "There is no 82."

    live(check)


def test_talk_that_is_no_number_does_nothing_here():
    async def check(s, agent):
        await agent._heard_here("what a nice page", s.clock.now())
        await agent._heard_here("seven", s.clock.now())  # no numbers are shown
        assert not s.ran and not s.drawn and not s.told

    live(check)


def test_the_ear_hands_over_each_short_utterance():
    async def run():
        heard, sizes = [], []

        async def transcribe(pcm, rate):
            sizes.append(len(pcm) / 2 / rate)
            return "seven" if len(sizes) > 1 else ""

        async def on(text, started):
            heard.append(text)
            raise RuntimeError("a click that failed ends no hearing")

        clock = [0.0]
        ear = Ear(on, lambda: clock[0], transcribe)
        task = asyncio.create_task(ear.run())
        loud, quiet = b"\x00\x20\x00\xe0" * (RATE // 50), b"\0\0" * (RATE // 25)

        def talk(seconds):
            for i in range(int((seconds + 0.6) * 25)):
                clock[0] += 0.04
                ear.feed(loud if i < seconds * 25 else quiet)

        talk(0.5)
        await asyncio.sleep(0.05)
        assert heard == ["seven"] and 0 < ear.started_t < 0.3
        talk(8)  # a long request is the model's
        await asyncio.sleep(0.05)
        assert heard == ["seven"]
        talk(0.5)
        await asyncio.sleep(0.05)
        assert heard == ["seven"] * 2 and len(ear.errors) == 2
        task.cancel()

    asyncio.run(run())


# ------------------------------------------------------------------ never ask
def button(title, dialog=None):
    return dict(role="button", title=title, **({"dialog": dialog} if dialog else {}))


def test_what_cannot_be_undone_needs_the_users_word():
    for title, said in [("Send", "okay send it"), ("Post reply", "reply to Ann"), ("Delete account", "delete it"),
                        ("Pay now", "yes pay"), ("Send feedback", "send feedback"), ("Settings", "x")]:  # fmt: skip
        assert unsaid(button(title), said) is None, title
    for title, said in [("Send", "click the arrow"), ("Delete account", "open my account"), ("Pay now", "go on"),
                        ("Post", ""), ("Delete", "send it")]:  # fmt: skip
        assert unsaid(button(title), said), title
    # A plain button in a dialog that deletes.
    assert unsaid(button("OK", "Delete 3 files?"), "click the blue one")
    assert unsaid(button("OK", "Delete 3 files?"), "click ok") is None
    assert unsaid(button("Cancel", "Delete 3 files?"), "close it") is None
    assert unsaid(dict(role="text", title="Send"), "") is None
    chat = dict(role="field", title="Type a message")
    assert unsaid_key("enter", "write hello to Ann", chat) == "send"
    assert unsaid_key("enter", "message Ann hello", chat) is None
    assert unsaid_key("enter", "type hello and press enter", chat) is None
    assert unsaid_key("enter", "look for shoes", dict(role="field", title="Search")) is None
    assert unsaid_key("delete", "remove the first line", None) is None
    assert unsaid_key("delete", "clean this", None) == "delete"


MAIL = [*NEWS[:2], el("button", "Delete mail", 100, 200), el("button", "Archive", 300, 200)]


def test_never_ask_puts_a_number_on_a_guess_that_would_delete(monkeypatch):
    monkeypatch.setattr("glider.live.agent.WORDS_WAIT", 1)

    async def check(s, agent):
        says(agent, "tidy up this mail")
        out = await agent.tool_act(['click @"Delete mail"'])
        assert not out["ok"] and "was not clicked" in out["error"] and not s.ran
        assert [m[0] for m in s.drawn[-1]] == [1]
        # The model cannot answer for the user.
        out = await agent.tool_act(["click number 1"])
        assert not out["ok"] and "the user must say" in out["error"] and not s.ran
        says(agent, "one")
        assert (await agent.tool_act(["click number 1"]))["ok"] and s.ran == ["click 150 215"]
        # Asked for, it runs at once; and only once per time it is said.
        agent._last_act = None
        says(agent, "delete this mail")
        assert (await agent.tool_act(['click @"Delete mail"']))["ok"] and len(s.ran) == 2
        # Harmless controls are never held up.
        says(agent, "")
        assert (await agent.tool_act(['click @"Archive"']))["ok"]

    live(check, MAIL, mode="never_ask")


def test_never_ask_does_not_let_the_model_pick_which_one_to_delete(monkeypatch):
    monkeypatch.setattr("glider.live.agent.WORDS_WAIT", 1)
    rows = [dict(r, title="Delete") if r["role"] == "button" else r for r in FILES]

    async def check(s, agent):
        says(agent, "tidy up")
        out = await agent.tool_act(['click @"Delete"'])
        assert not out["ok"] and [m[0] for m in s.drawn[-1]] == [1, 2, 3]
        for own in ("click number 1", "click @t1"):
            assert not (await agent.tool_act([own]))["ok"] and not s.ran, own
        says(agent, "tidy up")
        await agent.tool_act(['click @"Delete"'])
        says(agent, "the second one")  # the user answered
        assert (await agent.tool_act(["click number 2"]))["ok"] and s.ran == ["click 850 275"]

    live(check, rows, mode="never_ask")


def test_never_ask_waits_for_a_late_transcript():
    async def check(s, agent):
        says(agent, "")
        act = asyncio.create_task(agent.tool_act(['click @"Delete mail"']))
        await asyncio.sleep(0.25)
        await agent._on_event(LiveEvent("transcript_in", text="delete that mail"))
        assert (await act)["ok"] and s.ran == ["click 150 215"]

    live(check, MAIL, mode="never_ask")


def test_a_number_heard_wrong_never_deletes():
    async def check(s, agent):
        agent.ear = SimpleNamespace(started_t=s.clock.now())
        await agent._heard_here("show numbers", s.clock.now())
        await agent._heard_here("two", s.clock.now())  # "Delete mail"
        assert not s.ran and "Say “one” to click it" in s.told[-1] and [m[0] for m in s.drawn[-1]] == [1]
        agent.ear.started_t = s.clock.now()
        await agent._heard_here("one", s.clock.now())
        assert s.ran == ["click 150 215"]

    live(check, MAIL, mode="never_ask")


def test_other_modes_keep_their_own_questions():
    async def check(s, agent):
        says(agent, "tidy up")
        assert (await agent.tool_act(['click @"Delete mail"']))["ok"]  # its gate asks, not this

    live(check, MAIL, mode="smooth")


# ------------------------------------------------------------------ no model
def test_without_a_model_numbers_names_and_simple_commands_work():
    async def check(s, agent):
        agent.offline = True
        s.platform = "windows"
        await agent._heard_here("scroll down", s.clock.now())
        assert s.ran[-1].startswith("scroll ")
        await agent._heard_here("click on subscribe now", s.clock.now())
        assert s.ran[-1] == "click 1060 135"
        await agent._heard_here("show numbers", s.clock.now())
        await agent._heard_here("two", s.clock.now())
        assert s.ran[-1] == "click 350 215"
        await agent._heard_here("write a poem about rain", s.clock.now())
        assert "needs Live's model" in s.told[-1] and len(s.ran) == 3

    live(check)


def test_live_falls_back_to_this_computer_when_no_model_answers(monkeypatch):
    async def run():
        s = _session()
        s.shows_numbers = lambda: True
        s.cfg.live_provider = "gemini-live:gemini-live-1"
        monkeypatch.setattr("glider.audio.local_speech.downloaded", lambda exclude="": "parakeet:v3")
        monkeypatch.setattr("glider.live.agent.Ear.local", lambda *a, **kw: None)

        async def refuse(self, *a):
            raise RuntimeError("HTTP 429")

        monkeypatch.setattr("glider.live.gemini.GeminiLiveBackend.connect", refuse)
        monkeypatch.setenv("GEMINI_API_KEY", "test-only")
        told = []
        emit = s.emit

        async def watched(kind, **data):
            told.append((kind, data))
            await emit(kind, **data)

        s.emit = watched
        await s.live_start()
        assert s.live.offline and s.live.resolver.grounder is None and s.live.resolver.chooser is None
        assert any(k == "say" and "429" in d["text"] for k, d in told)
        await s.live_stop()

    asyncio.run(run())


def test_the_prompt_tells_the_model_about_numbers():
    from glider.live.agent import LIVE_PROMPT

    assert "show numbers" in LIVE_PROMPT and "click number 7" in LIVE_PROMPT
    assert numbers.MAX_NUMBER >= max(labels(300))
