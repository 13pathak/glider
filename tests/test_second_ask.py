"""A model that says nothing is asked once more, beside the first request.

Offline: stand-in providers and short waits, no model or network."""

from __future__ import annotations

import asyncio

import pytest

from glider.decide.fake import FakeDecider
from glider.providers import second_ask
from glider.providers.base import ProviderError, StreamTiming
from test_brain import _clicks, _live

HANG = 30.0


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(second_ask, "SILENT_S", 0.03)
    monkeypatch.setattr(second_ask, "THINKING_S", 0.2)


class Remote:
    """Each request plays the next script: seconds to wait, text, an error,
    or "headers" (the server answered)."""

    supports_images = True
    supports_audio_in = False

    def __init__(self, *scripts, base_url="https://api.example.com/v1", name="example:model", **settings):
        self.name, self.base_url = name, base_url
        self.scripts, self.calls, self.closed = list(scripts), [], []
        self.timing = StreamTiming()
        vars(self).update(settings)

    async def stream(self, messages, **kw):
        self.calls.append(messages)
        n = len(self.calls)
        self.timing = StreamTiming()
        try:
            for step in self.scripts[n - 1]:
                if isinstance(step, (int, float)):
                    await asyncio.sleep(step)
                elif isinstance(step, Exception):
                    raise step
                elif step == "headers":
                    self.timing.mark_headers()
                else:
                    self.timing.mark_token()
                    yield step
        finally:
            self.closed.append(n)


def read(p):
    """What the caller gets, and when a second request went out."""
    again = []

    async def go():
        out = [c async for c in second_ask.stream(p, ["hi"], asked_again=again.append, max_tokens=5)]
        assert len(asyncio.all_tasks()) == 1, "nothing is left running"
        return "".join(out)

    return asyncio.run(asyncio.wait_for(go(), 5)), again


def test_a_hung_request_is_overtaken_and_closed():
    p = Remote([HANG, "late"], ["click ", 0.01, "1 1\n"])
    text, again = read(p)
    assert text == "click 1 1\n" and len(p.calls) == 2 and len(again) == 1
    assert sorted(p.closed) == [1, 2]
    # The time the user waited counts from the first request.
    assert p.timing.first_token_at - p.timing.request_start >= 0.03


def test_a_model_that_answers_is_asked_once():
    p = Remote(["a", 0.1, "b"])
    assert read(p) == ("ab", []) and len(p.calls) == 1


def test_the_first_wins_when_it_writes_first_and_only_one_reply_is_used():
    p = Remote([0.06, "first"], [HANG, "second"])
    assert read(p)[0] == "first" and len(p.calls) == 2
    # Blank text is no answer yet.
    p = Remote(["\n", HANG], ["second"])
    assert read(p)[0] == "second"


def test_one_failure_waits_for_the_other_and_two_are_a_failure():
    down = ProviderError("HTTP 503 from x", status=503)
    assert read(Remote([0.08, "ok"], [down]))[0] == "ok"
    assert read(Remote([0.05, down], [0.06, "ok"]))[0] == "ok"
    with pytest.raises(ProviderError):
        read(Remote([0.05, down], [down]))


def test_a_failure_before_the_wait_is_over_is_the_callers():
    p = Remote([ProviderError("HTTP 401 from x", status=401)])
    with pytest.raises(ProviderError):
        read(p)
    assert len(p.calls) == 1


def test_a_failure_after_the_first_word_is_never_asked_again():
    p = Remote(["click 1 1\n", ProviderError("HTTP 503 from x", status=503)])
    with pytest.raises(ProviderError):
        read(p)
    assert len(p.calls) == 1


@pytest.mark.parametrize(
    "script, settings",
    [
        (["headers", 0.1, "ok"], {}),  # the server answered: the model is thinking
        ([0.1, "ok"], {"name": "gemini:gemini-3.8-flash", "thinking": {"thinkingLevel": "high"}}),
        (["headers", 0.1, "ok"], {"name": "gemini:gemini-3-pro", "thinking": None}),
        ([0.1, "ok"], {"reasoning_effort": "high"}),
        ([0.1, "ok"], {"name": "openrouter:x/y", "reasoning_required": True}),
    ],
)
def test_a_model_that_thinks_gets_longer(script, settings):
    p = Remote(script, ["second"], **settings)
    assert read(p) == ("ok", [])
    p = Remote([*script[:-2], HANG], ["second"], **settings)
    text, again = read(p)
    assert text == "second" and again[0] >= 0.2


@pytest.mark.parametrize("name", ["openrouter:anthropic/claude-haiku-5.5", "deepseek:deepseek-flash"])
def test_a_model_told_not_to_think_is_stuck_even_when_the_server_answered(name):
    # OpenRouter answers at once and sends "processing" until the model writes.
    p = Remote(["headers", HANG], ["ok"], name=name)
    text, again = read(p)
    assert text == "ok" and again[0] < 0.2


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:11434/v1", "http://localhost:1234", "http://[::1]:8000/v1", "", None]
)
def test_a_model_on_this_computer_is_never_asked_twice(url):
    p = Remote([0.1, "ok"], ["second"], base_url=url)
    assert read(p) == ("ok", []) and len(p.calls) == 1


def test_stopping_closes_both_requests():
    async def go():
        p = Remote([HANG], [HANG])
        task = asyncio.create_task(anext(second_ask.stream(p, ["hi"])))
        while len(p.calls) < 2:
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert sorted(p.closed) == [1, 2] and len(asyncio.all_tasks()) == 1

    asyncio.run(asyncio.wait_for(go(), 5))


def test_a_task_goes_on_after_a_hung_request_and_acts_once():
    brain, _, backend, sink = _live(
        "", decider=FakeDecider({"risk": 0, "step_done": 0.99}), max_turns=1, early_done_threshold=None
    )
    brain.provider = Remote([HANG, "click 9 9\n"], ["click 100 200\n"])
    result = asyncio.run(asyncio.wait_for(brain.run("open the report"), 20))
    assert result.status != "error", result.error
    assert _clicks(backend) == 1 and len(brain.provider.calls) == 2
