"""The app's safety check choice (session.create `safety_check`): careful
(the configured decider, the default), quick typing (one plain line typed
into the Private app's focused text control gets the offline check), the
fast OpenAI model, or offline everywhere. Only the app that started the brain
loosens it, and the brain says which one it uses. No model calls, no network,
no OS input."""

import asyncio

import pytest

from glider.commands import parse_line
from glider.config import Config
from glider.decide.fake import FakeDecider
from glider.server.session import FAST_DECIDER, Session

from brain_host import as_brain_host
from test_server import client

NOTEPAD = {"role": "document", "title": "Text editor"}


def risk_calls(d: FakeDecider) -> int:
    return sum("risk" in c["questions"] for c in d.calls)


# ---------------------------------------------------------------- the choice
@pytest.mark.parametrize(
    "choice, decider",
    [("careful", "fake"), ("quick_typing", "fake"), ("offline", "fake")],
)
def test_the_app_that_started_the_brain_picks_the_safety_check(choice, decider):
    async def run():
        async with client("background", safety_check=choice) as (ws, s):
            assert s.owner
            assert s.safety_check == choice and s.decider_name() == decider

    asyncio.run(run())


@pytest.mark.parametrize("choice", ["quick_typing", "offline", "fast_model"])
def test_another_client_cannot_loosen_the_safety_check(choice, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-key")

    async def run():
        async with client("background", owner_token=None, safety_check=choice) as (ws, s):
            assert not s.owner
            assert s.safety_check == "careful" and s.decider_name() == "fake"

    asyncio.run(run())


def test_the_fast_model_needs_an_openai_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def run():
        async with client("background", safety_check="fast_model") as (ws, s):
            assert s.safety_check == "careful" and s.decider_name() == "fake"

    asyncio.run(run())


def test_with_a_key_the_fast_model_is_the_openai_decider(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-key")

    async def run():
        async with client("background", safety_check="fast_model") as (ws, s):
            assert s.safety_check == "fast_model" and s.decider_name() == FAST_DECIDER

    asyncio.run(run())


def test_a_kept_local_decider_never_becomes_the_fast_model(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-key")
    s = Session(Config(decider="local"))
    s.cfg.kept_local = ["decider"]
    s.owner = True
    assert not s.fast_decider_ok()


def test_session_created_names_the_decider_and_the_choice():
    async def run():
        s = Session(Config(decider="fake"))
        s.owner = True
        seen = []

        async def emit(kind, **data):
            seen.append((kind, data))

        s.emit = emit
        try:
            await s.create({"modes": ["dry-run"], "safety_check": "offline"})
        finally:
            await s.close()
        created = next(data for kind, data in seen if kind == "session.created")
        # Offline still asks the configured decider other questions: named.
        assert created["decider"] == "fake" and created["safety_check"] == "offline"

    asyncio.run(run())


def test_an_unknown_safety_check_is_refused():
    async def run():
        s = Session(Config(decider="fake"))
        try:
            with pytest.raises(ValueError):
                await s.create({"modes": ["dry-run"], "safety_check": "none"})
        finally:
            await s.close()

    asyncio.run(run())


# ---------------------------------------------------------------- quick typing in the gate
@pytest.fixture(autouse=True)
def windows_brain(monkeypatch):
    as_brain_host(monkeypatch, "windows")


async def assess(line, focus=NOTEPAD, held=(), quick=True):
    from glider.safety.gate import SafetyGate

    d = FakeDecider({"risk": 0})
    g = SafetyGate(d, platform="windows")
    if quick:
        g.quick_focus = lambda: focus
    v = await g.assess(parse_line(line), None, "Task: Direct commands", held=held)
    return v, risk_calls(d)


@pytest.mark.parametrize("line", ['type "hello"', 'type "good morning"', 'type "one, two, three."'])
def test_quick_typing_scores_one_plain_line_offline(line):
    v, calls = asyncio.run(assess(line))
    assert v.action == "allow" and calls == 0
    assert v.backend.startswith("quick typing")


@pytest.mark.parametrize(
    "focus",
    [
        None,  # unknown or stale focus
        {"role": "securefield", "title": "password"},
        {"role": "combobox", "title": "Font"},
        {"role": "document", "title": ""},  # unnamed
        {"role": "button", "title": "Save"},
        {"role": "field", "title": "Card number"},
        {"role": "field", "title": "Password"},
        {"role": "document", "title": "Text editor", "dialog": "Save changes?"},
    ],
)
def test_quick_typing_needs_a_named_ordinary_text_control(focus):
    v, calls = asyncio.run(assess('type "hello"', focus=focus))
    assert calls == 1 and not v.backend.startswith("quick typing")


@pytest.mark.parametrize("line", ['type "hello\\n"', 'type "a\\tb"', "press return", "press ctrl+enter", "click 40 18"])
def test_quick_typing_never_covers_return_tab_keys_or_clicks(line):
    v, calls = asyncio.run(assess(line))
    assert not v.backend.startswith("quick typing")


def test_quick_typing_never_covers_typing_under_a_held_key():
    v, calls = asyncio.run(assess('type "a"', held=("control",)))
    assert not v.backend.startswith("quick typing")


def test_careful_sends_plain_typing_to_the_decider():
    v, calls = asyncio.run(assess('type "hello"', quick=False))
    assert calls == 1 and v.backend == "fake"


@pytest.mark.parametrize("choice, gate", [("careful", "fake"), ("quick_typing", "fake"), ("offline", "local")])
def test_offline_changes_only_the_safety_gates_decider(choice, gate):
    async def run():
        async with client("background", safety_check=choice) as (ws, s):
            b = s.brain()
            assert b.gate.decider.name == gate
            assert b.decider.name == "fake"  # step checks and other questions

    asyncio.run(run())


def test_a_decider_a_caller_named_is_not_overridden_by_offline():
    async def run():
        async with client("background", safety_check="offline") as (ws, s):
            assert s.brain(decider="fake").gate.decider.name == "fake"

    asyncio.run(run())


# ---------------------------------------------------------------- smooth
async def smooth_verdict(line, targets=(), under="", smooth=True):
    from glider.safety.gate import SafetyGate

    d = FakeDecider({"risk": 0})
    g = SafetyGate(d, platform="windows")
    g.smooth = smooth
    v = await g.assess(parse_line(line), None, "Task: Direct commands", under=under, targets=list(targets))
    return v, risk_calls(d)


@pytest.mark.parametrize(
    "line, target",
    [
        ("click 500 300", {"role": "button", "title": "Post"}),
        ("click 500 300", {"role": "button", "title": "Send"}),
        ("click 500 300", {"role": "link", "title": "Delete account"}),
        ("click 500 300", {"role": "menuitem", "title": "Delete post"}),
        ("click 500 300", {"role": "button", "title": "Pay now"}),
        ("click 500 300", {"role": "button", "title": "OK", "dialog": "Delete this post?"}),
        ("press return", {"role": "field", "title": "Post text"}),
        ("press return", {"role": "field", "title": "Message #general"}),
        ("press return", {"role": "field", "title": ""}),
        ("press ctrl+return", {"role": "field", "title": "Post text"}),
    ],
)
def test_smooth_still_asks_before_what_cannot_be_taken_back(line, target):
    v, _ = asyncio.run(smooth_verdict(line, [target]))
    assert v.action == "confirm", v.reason


@pytest.mark.parametrize(
    "line, target",
    [
        ("click 500 300", {"role": "article", "title": "A post about sending mail"}),
        ("click 500 300", {"role": "button", "title": "Reply"}),
        ("click 500 300", {"role": "button", "title": "12 Replies. Reply"}),
        ("click 500 300", {"role": "button", "title": "Sign in"}),
        ("click 500 300", {"role": "field", "title": "Post text"}),
        ("press return", {"role": "combobox", "title": "Search query"}),
        ("press return", {"role": "document", "title": "Text editor"}),
    ],
)
def test_smooth_lets_opening_reading_and_searching_run(line, target):
    # Careful asks for most of these: smooth exists for them.
    v, _ = asyncio.run(smooth_verdict(line, [target]))
    assert v.action == "allow", v.reason


def test_smooth_clicks_on_harmless_named_controls_need_no_score():
    v, calls = asyncio.run(smooth_verdict("click 500 300", [{"role": "button", "title": "Like"}]))
    assert v.action == "allow" and calls == 0 and v.backend == "smooth"
    # Unnamed, risky or in a dialog: the decider still scores it.
    for target in (
        {"role": "button", "title": ""},
        {"role": "button", "title": "Reply"},
        {"role": "button", "title": "Close", "dialog": "Settings"},
    ):
        _, calls = asyncio.run(smooth_verdict("click 500 300", [target]))
        assert calls == 1, target
    _, calls = asyncio.run(smooth_verdict("click 500 300", [{"role": "button", "title": "Like"}], under="Delete"))
    assert calls == 1


def test_smooth_still_asks_when_the_focus_is_unknown():
    v, _ = asyncio.run(smooth_verdict('type "hi there"'))
    assert v.action == "confirm" and "unknown" in v.reason


def test_only_the_app_that_started_the_brain_gets_smooth():
    async def run(owner):
        kwargs = {} if owner else {"owner_token": None}
        async with client("background", safety_check="smooth", **kwargs) as (ws, s):
            return s.safety_check

    assert asyncio.run(run(True)) == "smooth"
    assert asyncio.run(run(False)) == "careful"


def test_the_log_names_the_kind_of_rule_that_asked_never_the_target():
    from glider.safety.gate import ask_class

    assert ask_class('target is button "Post" (confirmed by user)') == "risky_name"
    assert ask_class("the focused element is unknown (not confirmed)") == "focus_unknown"
    assert ask_class('the focused element is field "x", where Return may send (confirmed by user)') == "return_may_send"
    assert ask_class("sends: control+return (not confirmed)") == "send_keys"
    assert ask_class("risk 0.80 >= 0.5 (confirmed by user)") == "score"
    assert ask_class("") is None and ask_class("fast path: field") is None


# ---------------------------------------------------------------- never ask
def test_never_ask_asks_nothing_and_scores_nothing():
    from glider.safety.gate import SafetyGate

    async def run(line, targets=()):
        d = FakeDecider({"risk": 1})
        g = SafetyGate(d, platform="windows")
        g.never_ask = True
        v = (
            await g.check(parse_line(line), None, "Task: x")
            if not targets
            else await g.finalize(
                parse_line(line), await g.assess(parse_line(line), None, "Task: x", targets=list(targets))
            )
        )
        return v, risk_calls(d)

    for line, targets in [
        ("click 500 300", [{"role": "button", "title": "Post"}]),
        ("press ctrl+return", []),
        ("press return", [{"role": "field", "title": "Message #general"}]),
        ('type "hi there"', []),
        ("press alt+f4", []),
    ]:
        v, calls = asyncio.run(run(line, targets))
        assert v.action == "allow" and calls == 0, (line, v.reason)


def test_never_ask_still_refuses_what_the_rules_deny():
    from glider.safety.gate import SafetyGate

    g = SafetyGate(FakeDecider({"risk": 0}), platform="windows")
    g.never_ask = True
    for line in ('type "rm -rf /"', 'type "format c:"'):
        v = asyncio.run(g.check(parse_line(line), None, "Task: x"))
        assert v.action == "deny" and v.reason == "dangerous shell text", line


def test_only_the_app_that_started_the_brain_gets_never_ask():
    async def run(owner):
        kwargs = {} if owner else {"owner_token": None}
        async with client("background", safety_check="never_ask", **kwargs) as (ws, s):
            return s.safety_check

    assert asyncio.run(run(True)) == "never_ask"
    assert asyncio.run(run(False)) == "careful"


# ------------------------------------------------- smooth and Live's targets
def test_harmless_windows_shortcuts_need_no_risk_check():
    from glider.safety.gate import SafetyGate

    g = SafetyGate(platform="windows")
    for line in ("press alt+left", "press alt+right", "press win+ctrl+left", "press win+ctrl+right"):
        assert not g.needs_risk_check(parse_line(line)), line
    # Their neighbours still do: Alt+F4 closes, Win+Ctrl+D makes a desktop.
    for line in ("press alt+f4", "press win+ctrl+d", "press ctrl+w"):
        assert g.needs_risk_check(parse_line(line)), line


LIKE = {"role": "button", "title": "34 Likes. Like", "x": 790, "y": 710, "w": 40, "h": 30}


def live_session():
    cfg = Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture")
    return Session(cfg)


def test_a_live_click_on_a_named_control_passes_smooth_without_a_table():
    """22 Dec 2026: Drive across apps sends no element table, so Smooth could
    name nothing a Live click landed on and every click waited 2.5 s for the
    risk model (timing out three times in four). Live's own AX lookup for
    that line names it; a risky name still asks."""
    s = live_session()
    s.note_live_target(810, 725, LIKE)
    b = s.brain()
    # The brain's own plan for the click carries the name to the gate.
    plan = b._plan(parse_line("click 810 725"))
    assert plan["targets"] == [LIKE]
    assert b._under(parse_line("click 810 725")) != ""

    async def run():
        v, calls = await smooth_verdict("click 810 725", targets=plan["targets"])
        assert v.action == "allow" and calls == 0
        risky = dict(LIKE, title="Post")
        v, calls = await smooth_verdict("click 810 725", targets=[risky])
        assert calls == 1 or v.action != "allow"

    asyncio.run(run())


def test_only_the_exact_point_of_this_line_borrows_the_name():
    s = live_session()
    s.note_live_target(810, 725, LIKE)
    # The grounder's click inside the same box (the page may have scrolled
    # since): no name, so the risk model still looks.
    assert s.live_target_at(812, 725) is None
    assert s.brain()._plan(parse_line("click 812 725"))["targets"] == []
    # The next line starts afresh.
    s.clear_live_targets()
    assert s.live_target_at(810, 725) is None


def test_live_targets_expire_and_stay_few():
    from glider.server.session import LIVE_TARGET_S, LIVE_TARGETS

    s = live_session()
    for i in range(LIVE_TARGETS + 5):
        s.note_live_target(i, 0, dict(LIKE, title=f"b{i}"))
    assert len(s.live_targets) == LIVE_TARGETS
    t, x, y, el = s.live_targets[-1]
    s.live_targets[-1] = (t - LIVE_TARGET_S - 1, x, y, el)
    assert s.live_target_at(x, y) is None
