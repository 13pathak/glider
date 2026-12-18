"""The app's safety check choice (session.create `safety_check`): careful
(the configured decider, the default), quick typing (one plain line typed
into the Private app's focused text control gets the offline check), the
fast OpenAI model, or offline everywhere. Only the app that started the brain
loosens it, and the brain says which one it uses. No model calls, no network,
no OS input."""

import asyncio

import pytest

from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.server.session import FAST_DECIDER, Session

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
    from freefall.safety.gate import SafetyGate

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
