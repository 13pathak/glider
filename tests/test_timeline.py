"""The private report: what it holds, and above all what it never does."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from test_live_grid import ear
from test_live_numbers import live, says

from glider.clock import SessionClock
from glider.live.agent import LiveEvent
from glider.timeline import NOTED, Timeline, allowed, clean, says_wrong, seal_left, spoken, strict


# ------------------------------------------------------------------ words
@pytest.mark.parametrize(
    "said, kept",
    [
        ("Type dear Ann, I am ill", "Type [5 words]"),
        ("open notepad and type hello mum", "open notepad and type [2 words]"),
        ("Search for flats in Leeds", "Search for [3 words]"),
        ("open YouTube and search for rain sounds", "open YouTube and search for [2 words]"),
        ("google knee pain", "google [2 words]"),
        ("write an email to Bob saying I quit", "write [7 words]"),
        ("reply thanks, see you at nine", "reply [5 words]"),
        ("send Bob the address", "send [3 words]"),
        ("can you message Ann I am late", "can you message [4 words]"),
        ("and then post good morning everyone", "and then post [3 words]"),
        ("remind me to call the clinic", "remind me [4 words]"),
        ("click the search box and type cats", "click the search box and type [1 word]"),
    ],
)
def test_what_is_dictated_is_counted_not_kept(said, kept):
    assert spoken(said) == (kept, "dictation")


@pytest.mark.parametrize("said", ["my password is blue horse", "the pin is 4471", "blue horse is the passcode"])
def test_nothing_of_a_secret_is_kept(said):
    text, why = spoken(said)
    assert why == "secret" and text == f"[{len(said.split())} words]"


@pytest.mark.parametrize(
    "said",
    [
        "Click 53 A.",
        "scroll down three posts",
        "next post",
        "sure grid",
        "click the reply button",
        "open the search bar",
    ],
)
def test_commands_and_mishearings_are_kept(said):
    assert spoken(said) == (said, "")


def test_words_read_off_a_page_to_select_them_are_not_kept():
    assert spoken("Drag select marmalade.") == ("Drag select [1 word]", "page")
    assert spoken("select from blue to green lamp") == ("select [2 words] to [2 words]", "page")
    for said in ("select all", "Select five.", "select number 12", "select the second tab", "select it"):
        assert spoken(said) == (said, "")
    recs = [
        {"t": 1.0, "type": "heard", "by": "pc", "text": "and marmalade.", "known": False},
        {"t": 1.2, "type": "heard", "by": "live", "text": "Drag select [1 word]", "known": False, "cut": "page"},
        {"t": 6.0, "type": "heard", "by": "pc", "text": "Stroll up.", "known": False},
        {"t": 60.0, "type": "end"},
    ]
    assert [r.get("text") for r in clean(recs)] == ["[2 words]", "Drag select [1 word]", "Stroll up.", None]


@pytest.mark.parametrize("said, n", [("यह एक परीक्षण है।", 4), ("OK, это проверка", 3), ("네.", 1)])
def test_talk_in_another_script_is_counted_not_kept(said, n):
    assert spoken(said) == (f"[{n} word{'' if n == 1 else 's'}]", "talk")
    assert spoken("ouvre un café à côté") == ("ouvre un café à côté", "")


def test_what_the_pc_made_of_that_talk_is_not_kept_either(tmp_path):
    line = Timeline(tmp_path, SessionClock(), "s_1")
    line.heard("Yeah, a park is nigh.", "pc", 10.0)
    line.heard("यह एक परीक्षण है।", "live", 10.4)
    line.heard("Show grid.", "pc", 12.0, known=True)
    line.heard("So good.", "pc", 20.0)
    kept = [r["text"] for r in lines(line.rotate()) if r["type"] == "heard"]
    assert kept == ["[5 words]", "[4 words]", "Show grid.", "So good."]


def test_dictation_in_another_script_still_covers_what_follows():
    assert spoken("type यह एक परीक्षण है") == ("[5 words]", "dictation")
    assert spoken("my password is यह")[1] == "secret"


def test_addresses_long_numbers_and_keys_are_not_kept():
    assert spoken("it is ann at example dot com")[0].endswith("[email]")
    assert spoken("ann@example.com")[0] == "[email]"
    assert spoken("it is 555 0123 99")[0] == "it is [number]"
    assert spoken("five five five one two")[0] == "[number]"
    assert "sk-" not in spoken("the key sk-abcdefgh12345678 works")[0]


def test_only_ordinary_control_words_pass_the_strict_look():
    assert strict("click the red button for my knee clinic") == "click [2 words] button [4 words]"
    assert strict("click 53") == "click [1 word]"
    assert strict("type [4 words]") == "type [4 words]"


@pytest.mark.parametrize(
    "said",
    ["That was wrong.", "that's wrong", "Wrong one", "no that's not what I said", "you misheard me", "mark that as wrong",
     "Glider, that was wrong"],
)  # fmt: skip
def test_it_was_wrong(said):
    assert says_wrong(said)


@pytest.mark.parametrize(
    "said", ["what was wrong with that car", "click wrong", "that was great", "is that wrong for me"]
)
def test_other_talk_about_wrong_is_not_a_report(said):
    assert not says_wrong(said)


# ----------------------------------------------------------------- events
def test_an_event_keeps_only_listed_fields_and_plain_values():
    assert allowed("ui_title", {"title": "Bank"}) is None
    assert allowed("live_number", {"kind": "pick", "ok": False, "fail": "moved", "title": "Pay Ann"}) == {
        "kind": "pick",
        "ok": False,
        "fail": "moved",
    }
    assert "fail" not in allowed("live_number", {"ok": False, "fail": "could not find Pay Ann"})
    kept = allowed("timing", {"command": 'type "dear Ann"', "extra": {"error": "x: Ann", "verdict": "allow"}})
    assert kept == {"command": "type", "failed": True, "verdict": "allow"}
    assert allowed("timing", {"command": "Ann said"})["command"] == "other"
    kept = allowed("live_tool", {"verbs": ["click", "Ann"], "keys": ["ctrl+t", "a", "shift+h", "enter"]})
    assert kept == {"verbs": ["click", "other"], "keys": ["ctrl+t", "enter"]}
    assert allowed("run_done", {"status": "done", "summary": "sent it to Ann"}) == {"status": "done"}
    assert allowed("draw_refused", {"line": "circle Ann", "reason": "Ann"}) == {}


# ---------------------------------------------------------- the last look
def heard(t, text, by="pc", known=False):
    text, cut = spoken(text)
    return {"t": t, "type": "heard", "by": by, "text": text, "known": known, **({"cut": cut} if cut else {})}


def texts(*records, ended=True):
    out = clean([*records, *([{"t": 999, "type": "end"}] if ended else [])])
    assert not any("cut" in r for r in out)
    return [r["text"] for r in out if r["type"] == "heard"]


TYPED = {"type": "live_tool", "verbs": ["click", "type"]}


def test_dictation_goes_on_until_the_next_command():
    assert texts(heard(1, "type this"), heard(5, "dear Ann I am ill"), heard(9, "click send")) == [
        "type [1 word]",
        "[5 words]",
        "click send",
    ]
    assert texts(heard(1, "type this"), heard(5, "show grid", known=True), heard(9, "sure grid")) == [
        "type [1 word]",
        "show grid",
        "sure grid",
    ]


def test_the_other_transcript_of_the_same_words_does_not_give_them_away():
    assert texts(heard(1, "tipe dear Ann"), heard(1.4, "type dear Ann", "live")) == ["[3 words]", "type [2 words]"]


def test_words_that_led_to_typing_are_not_kept():
    # No verb says so; that the model typed does.
    assert texts(heard(1, "click next"), heard(30, "milk and eggs on the list"), {"t": 34, **TYPED}) == [
        "click next",
        "[3 words] on [1 word] list",
    ]


def test_a_command_heard_here_stays_when_the_model_types_later():
    assert texts(heard(1, "click 53 A", known=True), {"t": 3, **TYPED}) == ["click 53 A"]


def test_after_a_secret_even_commands_are_hidden():
    assert texts(heard(1, "my pin is"), heard(3, "four", known=True), heard(5, "seven", known=True)) == [
        "[3 words]",
        "[1 word]",
        "[1 word]",
    ]


def test_long_talk_keeps_only_control_words():
    said = "so I told him that the clinic called and we have to go there on Friday to open it"
    (out,) = texts(heard(1, said))
    assert "clinic" not in out and "Friday" not in out


def test_a_report_that_was_cut_off_is_careful_at_its_end():
    assert texts(heard(1, "click Subscribe"), heard(100, "milk and eggs"), ended=False) == [
        "click Subscribe",
        "[3 words]",
    ]


def test_a_growing_live_transcript_is_kept_once():
    assert texts(heard(1, "click", "live"), heard(1, "click Subscribe", "live")) == ["click Subscribe"]


# ------------------------------------------------------------------ files
def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_a_part_is_sealed_and_the_next_event_starts_another(tmp_path):
    line = Timeline(tmp_path, SessionClock(), "s_1", "win32")
    assert not list(tmp_path.iterdir()), "nothing to say yet"
    line.heard("sure grid", "pc")
    line.event("live_unused", by="ear", ok=True, words=2)
    first = line.rotate()
    recs = lines(first)
    assert [r["type"] for r in recs] == ["start", "heard", "live_unused", "end"]
    assert recs[0]["session"] == "s_1" and recs[0]["part"] == 1 and recs[0]["at"].endswith("+00:00")
    assert line.rotate() is None
    line.wrong("pc")
    line.close()
    line.heard("too late", "pc")
    assert len(list(tmp_path.glob("*.jsonl"))) == 2 and not list(tmp_path.glob("*.raw"))


def test_what_a_crash_left_is_sealed_later_and_an_empty_part_is_not_kept(tmp_path):
    line = Timeline(tmp_path, SessionClock(), "s_1")
    line.heard("click Subscribe", "pc", known=True)
    line._fh.write('{"t": 3, "type": "hea')
    line._fh.close()
    other = Timeline(tmp_path, SessionClock(), "s_2")
    other.event("live_state", on=True, provider="fake")
    other._fh.close()
    seal_left(tmp_path)
    (left,) = tmp_path.iterdir()
    assert left.suffix == ".jsonl" and lines(left)[-1]["text"] == "click Subscribe"


def test_a_disk_error_never_reaches_the_command(tmp_path):
    (tmp_path / "reports").write_text("a file, not a folder")
    line = Timeline(tmp_path / "reports", SessionClock(), "s_1")
    line.heard("click", "pc")
    assert line.rotate() is None


# ---------------------------------------------------------------- in Live


def test_a_live_session_is_reported(tmp_path):
    async def check(s, agent):
        s.timeline = s.telemetry = Timeline(tmp_path, s.clock, "s_1")
        s._reports = SimpleNamespace(wake=lambda: None)
        hears = ear(agent, s)
        await hears("Show numbers.")
        await hears("Three.")
        ran = len(s.ran)
        await hears("That was wrong.")
        assert s.told[-1] == NOTED and len(s.ran) == ran, "a remark: nothing is clicked for it"
        await hears("shogrid please now")
        says(agent, "")
        await agent._on_event(LiveEvent("activity", active=True))
        await agent._on_event(LiveEvent("transcript_in", text="type dear Ann"))
        await agent._on_event(LiveEvent("activity", active=True))
        recs = lines(s.timeline.rotate())
        got = [(r["by"], r["text"], r["known"]) for r in recs if r["type"] == "heard"]
        assert ("pc", "Show numbers.", True) in got and ("pc", "Three.", True) in got
        assert any(by == "live" and text == "type [2 words]" for by, text, _ in got), got
        kinds = [r["type"] for r in recs]
        assert kinds.count("wrong") == 1 and kinds.index("wrong") > kinds.index("live_number")
        assert "Ann" not in json.dumps(recs)

    live(check)


def test_with_reports_off_it_is_an_ordinary_sentence():
    async def check(s, agent):
        assert s.timeline is None
        await ear(agent, s)("That was wrong.")
        assert NOTED not in s.told

    live(check)
