"""Fast Voice affects scheduling only. Exercise both opt-in and ordinary sessions."""

import asyncio
from contextlib import suppress
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from test_live_agent_refs import _session
from test_live_clicks import NEWS, el
from test_live_numbers import live

from glider.audio import local_speech, read_wav
from glider.audio.sources import resample
from glider.config import Config, ConfigError, load_config
from glider.live import fast
from glider.live.ear import RATE, Ear

LOUD = b"\x00\x20\x00\xe0" * (RATE // 100)
QUIET = bytes(len(LOUD))


def recording(name):
    data, rate = read_wav(Path(__file__).parent / "fixtures" / "voice-bench" / f"{name}.wav")
    return resample(data, rate, RATE)


def test_fast_voice_is_an_explicit_boolean(tmp_path, monkeypatch):
    assert not Config().fast_voice
    path = tmp_path / "local.toml"
    path.write_text("fast_voice = true")
    monkeypatch.delenv("GLIDER_FAST_VOICE", raising=False)
    assert load_config(path).fast_voice
    monkeypatch.setenv("GLIDER_FAST_VOICE", "0")
    assert not load_config(path).fast_voice
    path.write_text('fast_voice = "on"')
    with pytest.raises(ConfigError):
        load_config(path)


def test_warmup_is_local_and_silent(monkeypatch):
    calls = []
    monkeypatch.setattr(local_speech, "problem", lambda spec: None)
    monkeypatch.setattr(local_speech, "_run", lambda *args: calls.append(args))

    class Inline:
        def __init__(self, target, args, **kwargs):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    monkeypatch.setattr(local_speech.threading, "Thread", Inline)
    local_speech.preload("parakeet:v3")
    local_speech.preload("parakeet:v3", prime=True)
    assert calls == [("parakeet:v3", None), ("parakeet:v3", bytes(local_speech.RATE))]


@pytest.mark.parametrize("enabled,early", [(False, "auto"), (True, "auto"), (True, "off")])
def test_mode_and_early_override_reach_the_live_ear(monkeypatch, enabled, early):
    async def run():
        s = _session()
        s.cfg.fast_voice, s.cfg.stt_early = enabled, early
        s.shows_numbers = lambda: True
        monkeypatch.setattr(Ear, "local", lambda heard, now: Ear(heard, now, AsyncMock(return_value="")))
        await s.live_start()
        try:
            ear = s.live.ear
            assert ear.vad.pre_roll_ms == (400 if enabled else 0)
            assert (ear.commands is not None) == (enabled and early != "off")
            assert (ear.prepare is not None) == (enabled and early != "off")
        finally:
            await s.live_stop()

    asyncio.run(run())


@pytest.mark.parametrize("name", ["pause", "trailing"])
@pytest.mark.parametrize("offset", range(20))
def test_smaller_packets_keep_the_complete_recording(name, offset):
    ear = Ear(None, lambda: 1, None)
    ear.accelerate(None, None)
    data = bytes(RATE * offset // 500) + recording(name)
    for i in range(0, len(data), len(QUIET)):
        ear.feed(data[i : i + len(QUIET)])
        assert ear.q.empty()
    for _ in range(26):
        ear.feed(QUIET)
    assert ear.q.qsize() == 1
    assert ear.q.get_nowait().ended


def test_twenty_ms_packets_preserve_four_hundred_ms_of_lead_in():
    ear = Ear(None, lambda: 0, None)
    ear.accelerate(None, None)
    for _ in range(25):
        ear.feed(QUIET)
    for _ in range(5):
        ear.feed(LOUD)
    assert ear.vad.utterance() == QUIET * 15 + LOUD * 5


def test_fast_voice_keeps_trailing_audio_on_both_looks():
    ear = Ear(None, lambda: 1, None, early=AsyncMock())
    ear.accelerate(None, None)
    ear._ready = True
    for _ in range(20):
        ear.feed(LOUD)
    for ticks in range(1, 14):
        ear.feed(QUIET)
        if ticks in (7, 13):
            clip = ear.q.get_nowait()
            assert clip.pcm.endswith(QUIET * ticks) and not clip.ended
        assert ear.q.empty()


def test_acoustic_match_requires_two_agreeing_complete_examples_and_no_rival():
    pytest.importorskip("numpy")

    async def run():
        c = fast.Commands()
        pcm = recording("scroll")
        for p in range(2):
            assert not await c.recognize(p, pcm)
            c.finish(p, "Scroll down.")
        assert await c.recognize(2, pcm) == "scroll down"
        assert not await c.recognize(3, recording("find"))
        assert not await c.recognize(4, recording("click"))
        assert not await c.recognize(5, bytes(len(pcm)))
        assert not await c.recognize(6, recording("trailing"))
        c.examples["scroll up"] = c.examples["scroll down"][:1]
        assert not await c.recognize(7, pcm)
        c.clear()
        assert not c.examples and c.pending is None
        assert not await c.recognize(8, pcm)
        c.finish(9, "scroll down")
        assert not c.examples
        c.finish(8, "click the Delete button")
        assert not c.examples

    asyncio.run(run())


def test_no_numpy_still_uses_regular_speech(monkeypatch):
    def unavailable(_):
        raise ImportError()

    monkeypatch.setattr(fast, "features", unavailable)
    assert not asyncio.run(fast.Commands().recognize(1, LOUD))


@pytest.mark.parametrize(
    "spec,mode,active",
    [("parakeet:v3", "auto", True), ("parakeet:v3", "off", False), ("openai:whisper-1", "on", False)],
)
def test_shorter_talk_pause_is_local_only_and_does_not_dispatch(monkeypatch, spec, mode, active):
    async def run():
        s = _session()
        s.cfg.fast_voice, s.cfg.stt_early, s.cfg.stt = True, mode, spec
        model = AsyncMock()
        model.transcribe.return_value = "scroll down"
        monkeypatch.setattr("glider.server.session.make_stt", lambda *args, **kwargs: model)
        try:
            for chunk in [LOUD] * 30 + [QUIET] * 6:
                s.audio.extend(chunk)
                s.feed_early(chunk)
            await asyncio.sleep(0)
            assert model.transcribe.await_count == int(active)
            assert not s.job and not s.transcription and not s.tasks.list()
        finally:
            await s.close()

    asyncio.run(run())


def test_a_template_disagreement_reaches_the_complete_request_path():
    async def run():
        finish = asyncio.Event()
        moved = asyncio.Event()
        heard = AsyncMock()

        async def early(text, started):
            if not moved.is_set():
                assert text == "scroll down"
                moved.set()
                return True
            return False

        async def transcript(pcm, rate):
            if pcm != bytes(RATE):
                await finish.wait()
            return "scroll up"

        ear = Ear(heard, lambda: 1, transcript, early=early)
        ear.accelerate(None, None)
        ear.commands.recognize = AsyncMock(return_value="scroll down")
        task = asyncio.create_task(ear.run())
        try:
            await asyncio.sleep(0)
            for part in [LOUD] * 20 + [QUIET] * 10:
                ear.feed(part)
            await asyncio.wait_for(moved.wait(), 1)
            assert not heard.called
            finish.set()
            for _ in range(16):
                ear.feed(QUIET)
            for _ in range(40):
                await asyncio.sleep(0)
            heard.assert_awaited_once_with("scroll up", 1)
            assert not ear.errors
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(run())


def test_stop_during_a_template_lookup_cannot_act_later():
    async def run():
        started = asyncio.Event()
        early, heard = AsyncMock(), AsyncMock()

        async def match(*args):
            started.set()
            await asyncio.Event().wait()

        ear = Ear(heard, lambda: 1, AsyncMock(return_value="scroll down"), early=early)
        ear.accelerate(None, None)
        ear.commands.recognize = match
        task = asyncio.create_task(ear.run())
        try:
            await asyncio.sleep(0)
            for part in [LOUD] * 20 + [QUIET] * 10:
                ear.feed(part)
            await asyncio.wait_for(started.wait(), 1)
            await asyncio.gather(ear.discard(), return_exceptions=True)
            for _ in range(24):
                ear.feed(QUIET)
            await asyncio.sleep(0)
            assert not early.called and not heard.called and not task.done()
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(run())


@pytest.mark.parametrize("word", ["scroll down", "open the find bar", "click the search button"])
def test_repeats_can_move_only_if_reversible_and_never_twice(word):
    async def run():
        actions, ready = [], []
        finish = asyncio.Event()
        waiting = asyncio.Event()

        async def recognize(pcm, rate):
            if pcm != bytes(RATE):
                waiting.set()
                await finish.wait()
            return word

        async def act(text, started):
            if text not in fast.REPEAT:
                return False
            actions.append(text)
            return True

        heard = AsyncMock()
        ear = Ear(heard, lambda: 1, recognize, early=act)
        ear.accelerate(lambda text, started: ready.append(text), lambda: ready.clear())
        ear.commands.recognize = AsyncMock(return_value=word)
        task = asyncio.create_task(ear.run())
        try:
            await asyncio.sleep(0)
            for part in [LOUD] * 20 + [QUIET] * 8:
                ear.feed(part)
            await asyncio.wait_for(waiting.wait(), 1)
            assert not actions and not heard.called
            for _ in range(3):
                ear.feed(QUIET)
            for _ in range(4):
                await asyncio.sleep(0)
            assert actions == ([word] if word == "scroll down" else [])
            assert not heard.called
            finish.set()
            for _ in range(15):
                ear.feed(QUIET)
            for _ in range(35):
                await asyncio.sleep(0)
            assert len(actions) + heard.await_count == 1
            assert not ear.errors
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(run())


@pytest.mark.parametrize("invalidate", ["none", "frame", "app", "hold", "more speech", "stop", "expired"])
def test_prepare_is_one_read_only_and_stale_lookups_are_not_used(invalidate):
    async def check(s, agent):
        s.platform = "windows"
        query = agent.resolver.control_query = AsyncMock(wraps=agent.resolver.control_query)
        started = s.clock.now()
        phrase = "Click the Search button"
        agent._prepare_voice(phrase, started)
        p = agent._preview
        assert p is not None
        assert await p.task
        agent._prepare_voice(phrase, started)
        assert query.await_count == 1 and not s.ran
        if invalidate == "frame":
            s.ring.changes += 1
        elif invalidate == "app":
            s.target_app = "Notepad"
        elif invalidate == "hold":
            s.frames_held = "private"
        elif invalidate == "more speech":
            agent._drop_preview()
        elif invalidate == "stop":
            agent.cancel_tools()
        elif invalidate == "expired":
            p.at -= 1
        if invalidate != "none":
            assert not await agent._prepared(p.key, started)
            assert not s.ran
        else:
            await agent._heard_here(phrase, started)
            assert s.ran == ["press #7"] and query.await_count == 1
            assert not await agent._prepared(p.key, started)

    live(check, [*NEWS, el("button", "Search", 200, 500)])


def test_browsing_read_is_reused_and_risky_words_do_not_prefetch():
    async def check(s, agent):
        s.platform = "windows"
        query = agent.resolver.ax_query = Mock(wraps=agent.resolver.ax_query)
        started = s.clock.now()
        for phrase in ["Click the Delete button", "Click the Send button", "Close tab", "Stop", "Search for Tom"]:
            agent._prepare_voice(phrase, started)
            assert agent._preview is None
        agent._prepare_voice("Open the find bar", started)
        assert await agent._preview.task and not s.ran
        await agent._heard_here("Open the find bar", started)
        assert query.call_count == 1 and s.ran == ["press ctrl+f"]

    live(check)
