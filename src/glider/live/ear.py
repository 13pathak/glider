"""Hears short commands on this computer while Live runs: "show numbers", a
number. Speech ends about half a second before the model answers it, and a
number then needs no model at all. Uses the speech model the user already
downloaded for push to talk; without one, Live's own model hears them."""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from ..audio import local_speech
from ..audio.vad import EnergyVAD

# A command is short. Longer speech is for the model and is not transcribed.
MAX_S = 6.0
HANGOVER_MS = 400
RATE = 24_000


class Ear:
    def __init__(self, heard: Callable[[str, float], Awaitable[None]], now: Callable[[], float], transcribe=None):
        self.heard, self.now = heard, now
        self.transcribe = transcribe
        self.vad = EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS)
        self.started_t = float("-inf")  # when the user last began to speak
        self.starts = 0  # and how often they have
        self.errors: list[str] = []
        self.q: asyncio.Queue[tuple[bytes, float]] = asyncio.Queue(maxsize=4)

    @classmethod
    def local(cls, heard, now) -> Ear | None:
        """None when no speech model can run here."""
        spec = local_speech.downloaded()
        if spec is None:
            return None
        return cls(heard, now, local_speech.LocalTranscription(spec, "en").transcribe)

    def feed(self, pcm: bytes) -> None:
        """Microphone PCM16 at 24 kHz; returns at once."""
        for ev in self.vad.feed(pcm, emit_speech=False):
            if ev.kind == "start":
                self.started_t = self.now()
                self.starts += 1
            elif ev.kind == "end" and len(ev.pcm) <= MAX_S * RATE * 2 and not self.q.full():
                self.q.put_nowait((ev.pcm, self.started_t))

    async def run(self) -> None:
        # Loaded before the first command, which would otherwise wait for it.
        try:
            await self.transcribe(b"\0" * RATE, RATE)
        except Exception as exc:
            self.errors.append(f"local speech: {type(exc).__name__}")
            return
        while True:
            pcm, started = await self.q.get()
            try:
                text = await self.transcribe(pcm, RATE)
            except Exception as exc:
                self.errors.append(f"local speech: {type(exc).__name__}")
                continue
            if text.strip():
                try:
                    await self.heard(text, started)
                except Exception as exc:  # one command failed: the next is heard
                    self.errors.append(f"heard here: {type(exc).__name__}")
