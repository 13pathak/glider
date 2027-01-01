"""A voice or only a noise: the gate in front of the loudness detector. The
model itself is not run here; `FakeModel` says what it would."""

from __future__ import annotations

import array
import asyncio
import math
from pathlib import Path

import pytest

from glider.audio import voice_gate
from glider.audio.vad import EnergyVAD
from glider.live.ear import RATE, Ear

np = pytest.importorskip("numpy")
CHUNK_S = 0.04


def tone(s: float, level: float = 0.2, hz: int = 300) -> bytes:
    n = int(RATE * s)
    return array.array("h", (int(level * 32767 * math.sin(2 * math.pi * hz * i / RATE)) for i in range(n))).tobytes()


class FakeModel:
    """Hears a voice in the 300 Hz tone and in nothing else."""

    def __init__(self, fails=False):
        self.fails, self.frames = fails, []

    def run(self, _, given):
        if self.fails:
            raise RuntimeError("no")
        x = given["input"][0]
        assert x.shape == (576,) and given["sr"] == 16000
        self.frames.append(x[64:])
        turns = int(np.sum(np.diff(np.sign(x)) != 0))
        voice = np.abs(x).max() > 0.01 and 15 <= turns <= 30
        return np.array([[0.9 if voice else 0.01]], np.float32), given["state"]


def heard(vad, *parts):
    pcm, step, events = b"".join(parts), int(RATE * CHUNK_S) * 2, []
    for i in range(0, len(pcm), step):
        events += [(e.kind, round(e.t, 2)) for e in vad.feed(pcm[i : i + step], emit_speech=False)]
    return events


def test_a_noise_neither_opens_nor_holds_a_command():
    noise, quiet = tone(2, hz=3000), tone(0.5, 0)
    alone = heard(EnergyVAD(rate=RATE), quiet, noise)
    assert alone and alone[0][0] == "start"
    gate = voice_gate.VoiceGate(FakeModel(), np)
    assert heard(EnergyVAD(rate=RATE, voice=gate.voice), quiet, noise) == []
    gate = voice_gate.VoiceGate(FakeModel(), np)
    events = heard(EnergyVAD(rate=RATE, voice=gate.voice), quiet, tone(1), noise)
    assert [k for k, _ in events] == ["start", "end"]
    assert 2.0 <= events[1][1] <= 2.2  # half a second after the voice, not after the noise


def test_the_voice_ends_as_soon_as_without_it():
    parts = tone(0.5, 0), tone(1), tone(1, 0)
    gate = voice_gate.VoiceGate(FakeModel(), np)
    with_it = heard(EnergyVAD(rate=RATE, voice=gate.voice), *parts)
    without = heard(EnergyVAD(rate=RATE), *parts)
    assert with_it[-1] == without[-1] and 0 <= with_it[0][1] - without[0][1] < 0.05


def test_the_model_gets_every_sample_at_16_khz():
    model = FakeModel()
    gate = voice_gate.VoiceGate(model, np)
    pcm = tone(1)
    for i in range(0, len(pcm), 1234):  # any packet length
        gate.voice(pcm[i : i + 1234])
    x = np.concatenate(model.frames)
    assert 15400 <= len(x) <= 16000 and np.abs(x).max() == pytest.approx(0.2, abs=0.01)
    assert np.sum(np.diff(np.sign(x[100:])) != 0) == pytest.approx(2 * 300 * (len(x) - 100) / 16000, abs=3)


@pytest.mark.parametrize("how", ["fails", "slow"])
def test_loudness_decides_alone_when_the_model_is_no_help(how, monkeypatch):
    monkeypatch.setattr(voice_gate, "SLOW_S", 0.0 if how == "slow" else 1.0)
    gate = voice_gate.VoiceGate(FakeModel(fails=how == "fails"), np)
    for _ in range(100):
        gate.voice(tone(0.04, hz=3000))
    assert not gate.ok and gate.near and gate.voice(tone(0.04, hz=3000))


def test_the_model_and_its_licence_are_in_the_package():
    here = Path(voice_gate.__file__).parent
    assert voice_gate.MODEL.stat().st_size == 1289603
    assert "MIT License" in (here / "silero_vad.LICENSE").read_text()


def test_the_ear_works_with_and_without_it():
    async def check(gate):
        got = []

        async def heard_it(text, started):
            got.append(text)

        async def transcribe(pcm, rate):
            return "scroll down" if any(pcm) else ""

        ear = Ear(heard_it, lambda: 0.0, transcribe)
        ear.load_gate = lambda: gate
        worker = asyncio.create_task(ear.run())
        while not ear._ready:
            await asyncio.sleep(0.01)
        assert ear.gate is gate and (ear.vad.voice is None) is (gate is None)
        pcm, step = tone(0.3, 0) + tone(0.8) + tone(0.8, 0), int(RATE * CHUNK_S) * 2
        for i in range(0, len(pcm), step):
            ear.feed(pcm[i : i + step])
            await asyncio.sleep(0)
        for _ in range(100):
            if got:
                break
            await asyncio.sleep(0.01)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        assert got == ["scroll down"]

    asyncio.run(check(None))
    asyncio.run(check(voice_gate.VoiceGate(FakeModel(), np)))


def test_the_real_model_when_it_can_run():
    pytest.importorskip("onnxruntime")
    gate = voice_gate.VoiceGate.load()
    assert gate is not None and not gate.near
    assert not gate.voice(tone(0.5, 0)) and gate.ok
