"""Hears short commands on this computer while Live runs: "show numbers", a
number. Speech ends about half a second before the model answers it, and a
number then needs no model at all. Uses the speech model the user already
downloaded for push to talk; without one, Live's own model hears them."""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from .. import web_targets
from ..audio import local_speech
from ..audio.early import EarlyTranscriber
from ..audio.utterance import is_stop
from ..audio.vad import EnergyVAD
from . import cursor, desktops, glide, numbers, scroll, shot, tabs

# A command is short. Longer speech is for the model and is not transcribed.
MAX_S = 6.0
# Match the normal speech endpoint. The recording "scroll down ... a bit
# more" has 480 ms of quiet before the qualifier. Recognize during that gap.
HANGOVER_MS = 500
# Live has time for extra trailing audio before the endpoint. At 150 ms,
# the local model sometimes misheard even the recorded "scroll down".
LIVE_PAUSE_MS = 240
RATE = 24_000


def _short_command(text: str) -> bool:
    """Recognized wording only. The agent still checks the actual context,
    including whether numbers are showing and the requested control exists."""
    if (
        is_stop(text)
        or numbers.command(text, grid=True)
        or glide.command(text, on=True)
        or scroll.command(text)
        or cursor.command(text)
        or cursor.click(text)
        or shot.command(text)
        or desktops.command(text)
        or tabs.command(text)
    ):
        return True
    req = web_targets.request(text)
    return bool(req and req.role and not req.scope and not req.x_only)


class Ear:
    name = "local"

    def __init__(self, heard: Callable[[str, float], Awaitable[None]], now: Callable[[], float], transcribe):
        self.heard, self.now = heard, now
        self.transcribe = transcribe
        self.vad = EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS)
        self.started_t = float("-inf")  # when the user last began to speak
        self.starts = 0  # and how often they have
        self.errors: list[str] = []
        self.q: asyncio.Queue[tuple[bytes, float, EarlyTranscriber | None]] = asyncio.Queue(maxsize=4)
        self.early_enabled = True
        self._ready = False
        self._early: EarlyTranscriber | None = None
        self._discard = False
        self._current: asyncio.Task | None = None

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
                self._discard = False
                if self._ready and self.early_enabled and not self.q.full():
                    self._early = EarlyTranscriber(self, RATE, pause_ms=LIVE_PAUSE_MS, noise_db=self.vad.noise_db)
            elif ev.kind == "end":
                early, self._early = self._early, None
                if not self._discard and len(ev.pcm) <= MAX_S * RATE * 2 and not self.q.full():
                    if early is not None:
                        early.feed(pcm, ev.pcm)
                    self.q.put_nowait((ev.pcm, self.started_t, early))
                elif early is not None:
                    early.cancel()
                return
        if self._early is not None:
            if self.vad.utterance_s > MAX_S:
                self._early.cancel()
                self._early = None
            else:
                self._early.feed(pcm, self.vad.utterance)

    def discard(self) -> asyncio.Task | None:
        """Stop also discards the unfinished sentence and any queued audio.
        Keep the VAD open so its tail cannot become a new command."""
        self._discard = True
        self.vad.discard_until_end()
        if self._early is not None:
            self._early.cancel()
            self._early = None
        while not self.q.empty():
            _, _, early = self.q.get_nowait()
            if early is not None:
                early.cancel()
        task = self._current
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            return task
        return None

    async def run(self) -> None:
        # Loaded before the first command, which would otherwise wait for it.
        try:
            await self.transcribe(b"\0" * RATE, RATE)
        except Exception as exc:
            self.errors.append(f"local speech: {type(exc).__name__}")
            return
        self._ready = True
        try:
            while True:
                pcm, started, early = await self.q.get()
                self._current = asyncio.create_task(self._finish(pcm, started, early))
                try:
                    await asyncio.gather(self._current)
                except asyncio.CancelledError:
                    # Stop cancels one request. Closing Live cancels this worker too.
                    worker = asyncio.current_task()
                    if worker is not None and worker.cancelling():
                        raise
                finally:
                    self._current = None
                    if early is not None:
                        early.cancel()  # Stop may have arrived before _finish started
        finally:
            self._ready = False
            self.discard()

    async def _finish(self, pcm: bytes, started: float, early: EarlyTranscriber | None) -> None:
        try:
            text = await early.take(total_bytes=len(pcm), accept=_short_command) if early is not None else None
            if text is None:
                text = await self.transcribe(pcm, RATE)
        except Exception as exc:
            self.errors.append(f"local speech: {type(exc).__name__}")
            return
        task = asyncio.current_task()
        if text and text.strip() and task is not None and not task.cancelling():
            try:
                await self.heard(text, started)
            except Exception as exc:  # one command failed: the next is heard
                self.errors.append(f"heard here: {type(exc).__name__}")
