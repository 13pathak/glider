"""The local recognizer may work ahead, but only a complete request may act."""

import asyncio
from contextlib import suppress
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_live_agent_refs import _session
from test_live_numbers import live

from glider.audio import read_wav
from glider.audio.sources import resample
from glider.live.agent import LiveAgent
from glider.live.base import LiveEvent
from glider.live.ear import RATE, Ear

LOUD = b"\x00\x20\x00\xe0" * (RATE // 50)  # 40 ms
QUIET = bytes(len(LOUD))
SOFT = b"\x68\x00\x98\xff" * (RATE // 50)  # -50 dB, below the VAD's voice threshold


def feed(ear, pcm, chunks):
    for _ in range(chunks):
        ear.feed(pcm)


async def cancel(task):
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("offset_ms", [0, 10, 20, 30])
@pytest.mark.parametrize("name", ["pause", "trailing"])
@pytest.mark.parametrize("after_fan", [False, True])
def test_a_pause_in_a_recorded_command_does_not_act_on_just_its_first_half(name, offset_ms, after_fan):
    # "Scroll down ... a bit more" has 480 ms of quiet in the middle.
    pcm, rate = read_wav(Path(__file__).parent / "fixtures" / "voice-bench" / f"{name}.wav")
    pcm = bytes(RATE * offset_ms // 1000 * 2) + resample(pcm, rate, RATE)
    ear = Ear(None, lambda: 1.0, None)
    if after_fan:
        feed(ear, LOUD, 12)
        feed(ear, b"\x58\x02\xa8\xfd" * (RATE // 50), 19)  # steady -35 dB until noise escape
        assert ear.q.qsize() == 1
        ear.q.get_nowait()
    for i in range(0, len(pcm), len(QUIET)):
        ear.feed(pcm[i : i + len(QUIET)])
        assert ear.q.empty()
    feed(ear, QUIET, 15)
    assert ear.q.qsize() == 1


def test_live_overlaps_local_recognition_but_waits_for_the_whole_pause():
    async def check():
        calls, heard = [], []
        ready, done = asyncio.Event(), asyncio.Event()

        async def transcribe(pcm, rate):
            calls.append(pcm)
            ready.set()
            return "scroll down"

        async def on(text, started):
            heard.append(text)
            done.set()

        ear = Ear(on, lambda: 1.0, transcribe)
        task = asyncio.create_task(ear.run())
        try:
            await asyncio.wait_for(ready.wait(), 1)
            ready.clear()
            feed(ear, LOUD, 10)
            feed(ear, QUIET, 5)
            await asyncio.sleep(0)
            assert len(calls) == 1  # allow enough trailing audio for short words
            feed(ear, QUIET, 2)
            await asyncio.wait_for(ready.wait(), 1)
            assert not heard and len(calls) == 2  # warmup and one early run
            feed(ear, QUIET, 5)
            await asyncio.sleep(0)
            assert not heard
            ear.feed(QUIET)
            await asyncio.wait_for(done.wait(), 1)
            assert heard == ["scroll down"] and len(calls) == 2
        finally:
            await cancel(task)

    asyncio.run(check())


def test_live_uses_the_complete_recording_for_an_open_ended_search():
    async def check():
        done = asyncio.Event()
        heard = []

        async def transcribe(pcm, rate):
            # A name can be spelled differently with more trailing silence.
            return "Search for Jev" if pcm.endswith(QUIET * 13) else "Search for Jet"

        async def on(text, started):
            heard.append(text)
            done.set()

        ear = Ear(on, lambda: 1.0, transcribe)
        task = asyncio.create_task(ear.run())
        try:
            await asyncio.sleep(0)
            feed(ear, LOUD, 10)
            feed(ear, QUIET, 13)
            await asyncio.wait_for(done.wait(), 1)
            assert heard == ["Search for Jev"]
        finally:
            await cancel(task)

    asyncio.run(check())


def test_even_a_quiet_continuation_invalidates_a_finished_local_guess():
    async def check(tail):
        calls, heard = [], []
        done = asyncio.Event()

        async def transcribe(pcm, rate):
            calls.append(pcm)
            return "close tab" if len(calls) == 2 else "close tab settings"

        async def on(text, started):
            heard.append(text)
            done.set()

        ear = Ear(on, lambda: 1.0, transcribe)
        task = asyncio.create_task(ear.run())
        try:
            await asyncio.sleep(0)
            feed(ear, LOUD, 12)
            feed(ear, QUIET, 7)
            for _ in range(5):
                await asyncio.sleep(0)
            assert len(calls) == 2 and not heard
            feed(ear, tail, 2)
            feed(ear, QUIET, 13)
            await asyncio.wait_for(done.wait(), 1)
            assert heard == ["close tab settings"]
            assert QUIET * 7 + tail * 2 in calls[-1]
        finally:
            await cancel(task)

    for tail in (LOUD, SOFT):
        asyncio.run(check(tail))


def test_stop_discards_the_open_pause_pending_audio_and_current_result():
    async def check():
        heard = []
        working, done = asyncio.Event(), asyncio.Event()

        async def transcribe(pcm, rate):
            if LOUD in pcm and not working.is_set():
                working.set()
                await asyncio.Event().wait()
            return "new tab"

        async def on(text, started):
            heard.append(text)
            done.set()

        ear = Ear(on, lambda: 1.0, transcribe)
        task = asyncio.create_task(ear.run())
        try:
            await asyncio.sleep(0)
            feed(ear, LOUD, 10)
            feed(ear, QUIET, 13)
            await asyncio.wait_for(working.wait(), 1)
            feed(ear, LOUD, 10)
            feed(ear, QUIET, 13)
            feed(ear, LOUD, 10)
            feed(ear, QUIET, 7)
            ear.discard()
            feed(ear, QUIET, 6)
            for _ in range(10):
                await asyncio.sleep(0)
            assert not heard
            feed(ear, LOUD, 10)
            feed(ear, QUIET, 13)
            await asyncio.wait_for(done.wait(), 1)
            assert heard == ["new tab"]
        finally:
            await cancel(task)

    asyncio.run(check())


def test_stop_during_the_first_80_ms_drops_the_rest_of_that_command():
    ear = Ear(None, lambda: 1.0, None)
    feed(ear, LOUD, 2)
    assert ear.starts == 0  # not yet the 90 ms needed to open the VAD
    ear.discard()
    feed(ear, LOUD, 8)
    feed(ear, QUIET, 13)
    assert ear.q.empty()
    feed(ear, LOUD, 10)
    feed(ear, QUIET, 13)
    assert ear.q.qsize() == 1


def test_local_command_does_not_wait_for_an_audio_upload():
    async def check():
        s = _session()
        await s.live_start()
        a = s.live
        waiting, heard = asyncio.Event(), asyncio.Event()

        async def blocked(pcm, rate):
            waiting.set()
            await asyncio.Event().wait()

        async def transcribe(pcm, rate):
            return "scroll down"

        async def on(text, started):
            heard.set()

        a.backend.send_audio = blocked
        a.ear = Ear(on, s.clock.now, transcribe)
        a.loops.append(asyncio.create_task(a.ear.run()))
        try:
            a.feed_audio(LOUD)
            await asyncio.wait_for(waiting.wait(), 1)
            feed_audio = [LOUD] * 9 + [QUIET] * 13
            for chunk in feed_audio:
                a.feed_audio(chunk)
            await asyncio.wait_for(heard.wait(), 1)
        finally:
            await s.live_stop()

    asyncio.run(check())


def test_local_scroll_queued_behind_a_model_scroll_does_not_scroll_twice():
    async def check(s, agent):
        entered, finish = asyncio.Event(), asyncio.Event()
        act = s.live_act

        async def slow(lines):
            entered.set()
            await finish.wait()
            return await act(lines)

        s.live_act = slow
        started = s.clock.now() - 0.1
        model = asyncio.create_task(agent.tool_act(["scroll down"]))
        await asyncio.wait_for(entered.wait(), 1)
        local = asyncio.create_task(agent._heard_here("Scroll down.", started))
        await asyncio.sleep(0)
        finish.set()
        await asyncio.gather(local, model)
        assert len(s.ran) == 1

    live(check)


def test_early_failure_retries_at_the_end_and_off_never_starts_early():
    async def check(enabled):
        calls, heard = [], []
        done = asyncio.Event()

        async def transcribe(pcm, rate):
            calls.append(pcm)
            if enabled and len(calls) == 2:
                raise OSError("first try")
            return "scroll down"

        async def on(text, started):
            heard.append(text)
            done.set()

        ear = Ear(on, lambda: 1.0, transcribe)
        ear.early_enabled = enabled
        task = asyncio.create_task(ear.run())
        try:
            await asyncio.sleep(0)
            feed(ear, LOUD, 10)
            feed(ear, QUIET, 7)
            for _ in range(5):
                await asyncio.sleep(0)
            assert len(calls) == 1 + enabled and not heard
            feed(ear, QUIET, 6)
            await asyncio.wait_for(done.wait(), 1)
            assert heard == ["scroll down"] and len(calls) == 2 + enabled
            assert calls[-1] == LOUD * 10 + QUIET * 13
        finally:
            await cancel(task)

    asyncio.run(check(True))
    asyncio.run(check(False))


def test_live_connect_and_local_warmup_overlap_and_failure_leaves_no_worker(monkeypatch):
    async def check():
        s = _session()
        started, stopped = asyncio.Event(), asyncio.Event()

        async def transcribe(pcm, rate):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def fail(*args):
            await asyncio.wait_for(started.wait(), 1)
            raise OSError("unavailable")

        await s.live_start()
        try:
            agent = LiveAgent(s, s.live.backend, s.live.resolver, None)
            monkeypatch.setattr(agent, "_numbers_ok", lambda: True)
            monkeypatch.setattr(Ear, "local", lambda heard, now: Ear(heard, now, transcribe))
            monkeypatch.setattr(agent.backend, "connect", fail)
            s.cfg.stt_early = "off"
            with pytest.raises(OSError, match="unavailable"):
                await agent.start()
            assert not agent.ear.early_enabled
            assert stopped.is_set() and all(t.done() for t in agent.loops)
        finally:
            await s.live_stop()

    asyncio.run(check())


def test_duplex_local_stop_halts_work_before_the_provider_and_only_once():
    async def check(s, agent):
        agent.duplex = True
        s.stop = AsyncMock(wraps=s.stop)
        await agent._heard_here("Stop the timer", s.clock.now())
        s.stop.assert_not_awaited()
        await agent._heard_here("Stop.", s.clock.now())
        s.stop.assert_awaited_once()
        assert agent.heard_stop
        await agent._on_event(LiveEvent("transcript_in", text="Stop.", final=True))
        s.stop.assert_awaited_once()
        await agent._on_event(LiveEvent("activity", active=True))
        assert not agent.heard_stop

    live(check)


@pytest.mark.parametrize("source", ["local", "provider"])
def test_guard_wakes_on_words_without_waiting_another_poll_interval(source):
    async def check(s, agent):
        # Count event-loop turns, not milliseconds on the CI machine.
        waiting = asyncio.Event()

        def needs_words(words):
            waiting.set()
            return None if "delete" in words else "Delete"

        pending = asyncio.create_task(agent._unsaid(needs_words))
        try:
            await asyncio.wait_for(waiting.wait(), 1)
            if source == "local":
                await agent._heard_here("delete it", s.clock.now())
            else:
                await agent._on_event(LiveEvent("transcript_in", text="delete it"))
            await asyncio.sleep(0)
            assert pending.done() and pending.result() is None
        finally:
            await cancel(pending)

    live(check)
