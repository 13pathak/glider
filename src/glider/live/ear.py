"""Hears short commands on this computer while Live runs: "show numbers", a
number. Speech ends about half a second before the model answers it, and a
number then needs no model at all. Uses the speech model the user already
downloaded for push to talk; without one, Live's own model hears them.

An utterance ends after `HANGOVER_MS` of silence. Transcribing starts sooner,
in the first short pause, so the words are there when it ends. And what can be
undone (early.py) is done `ACT_MS` into the silence. If the user was not done,
the whole utterance follows, and `Early` puts it right.

Measured on 27 Dec 2026 with 7 computer voices, 336 clips: a look
after 120 ms reads a command nearly as well as one after 400, and 200 ms of
silence never fell where a phrase was cut to another command."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable

from ..audio import local_speech
from ..audio.vad import EnergyVAD

# A command is short. Longer speech is for the model and is not transcribed.
MAX_S = 6.0
LOOK_MS, ACT_MS, AGAIN_MS, HANGOVER_MS = 120, 200, 240, 400
RATE = 24_000


@dataclass
class _Said:
    pcm: bytes
    started: float
    pause: int  # the pause it was cut in
    ended: bool
    again: bool = False  # the second look in this pause


class Ear:
    """`early(text, started)` does it in the pause, if that is safe, and says
    whether it did. `knows(text)`: a command, so the end needs no
    transcription. `careful(text)`: one that goes by a letter at its end, which
    a cut after 120 ms got wrong twice in 56 clips: it is read again first. `began()`: the user starts to speak."""

    def __init__(
        self,
        heard: Callable[[str, float], Awaitable[None]],
        now: Callable[[], float],
        transcribe=None,
        *,
        early: Callable[[str, float], Awaitable[bool]] | None = None,
        knows: Callable[[str], bool] | None = None,
        careful: Callable[[str], bool] | None = None,
        began: Callable[[], None] | None = None,
    ):
        self.heard, self.now = heard, now
        self.transcribe = transcribe
        self.early, self.knows, self.began = early, knows or (lambda text: False), began
        self.careful = careful or (lambda text: False)
        self.vad = EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS)
        self.started_t = float("-inf")  # when the user last began to speak
        self.starts = 0  # and how often they have
        self.errors: list[str] = []
        self.q: asyncio.Queue[_Said] = asyncio.Queue(maxsize=4)
        self._pause = 0  # counts the pauses; speech after one ends it
        self._quiet = False  # in one now
        self._looked_again = False
        self._sure = asyncio.Event()  # it has lasted ACT_MS, or is over
        self._acted_in = float("-inf")  # the utterance (its start) something was done in early

    @classmethod
    def local(cls, heard, now, **more) -> Ear | None:
        """None when no speech model can run here."""
        spec = local_speech.downloaded()
        if spec is None:
            return None
        return cls(heard, now, local_speech.LocalTranscription(spec, "en").transcribe, **more)

    def feed(self, pcm: bytes) -> None:
        """Microphone PCM16 at 24 kHz; returns at once."""
        ended = False
        for ev in self.vad.feed(pcm, emit_speech=False):
            if ev.kind == "start":
                self._speaks()
                self.started_t = self.now()
                self.starts += 1
                if self.began is not None:
                    self.began()
            elif ev.kind == "end":
                ended = True
                self._sure.set()
                # What was done early has to be put right, however long it got.
                if len(ev.pcm) <= MAX_S * RATE * 2 or self._acted_in == self.started_t:
                    self._put(_Said(ev.pcm, self.started_t, self._pause, True))
        if ended or self.early is None:
            return
        silent = self.vad.silent_ms
        if not silent:
            if self._quiet:
                self._speaks()
            return
        if silent >= LOOK_MS and not self._quiet:
            self._quiet = True
            said = self.vad.utterance()
            if len(said) <= MAX_S * RATE * 2:
                self._put(_Said(said, self.started_t, self._pause, False))
        if silent >= ACT_MS:
            self._sure.set()
        if silent >= AGAIN_MS and not self._looked_again:
            self._looked_again = True
            said = self.vad.utterance()
            if len(said) <= MAX_S * RATE * 2:
                self._put(_Said(said, self.started_t, self._pause, False, again=True))

    def _speaks(self) -> None:
        self._pause += 1
        self._quiet = self._looked_again = False
        self._sure.set()  # whoever waits in the old pause sees that it is over
        self._sure = asyncio.Event()

    def _put(self, said: _Said) -> None:
        if not self.q.full():
            self.q.put_nowait(said)

    async def run(self) -> None:
        # Loaded before the first command, which would otherwise wait for it.
        try:
            await self.transcribe(b"\0" * RATE, RATE)
        except Exception as exc:
            self.errors.append(f"local speech: {type(exc).__name__}")
            return
        read, text, done = -1, "", -1  # the pause last read, its words, the last one acted in
        while True:
            said = await self.q.get()
            if done == said.pause:
                continue
            if not said.ended and said.pause != self._pause:
                continue  # they went on: the rest is coming
            if said.again and not (read == said.pause and self.careful(text)):
                continue
            known = said.ended and read == said.pause and self.knows(text)
            sure = self._sure
            if not known:
                try:
                    text, read = await self.transcribe(said.pcm, RATE), said.pause
                except Exception as exc:
                    self.errors.append(f"local speech: {type(exc).__name__}")
                    continue
            if said.again or not text.strip():
                continue
            try:
                if said.ended:
                    await self.heard(text, said.started)
                    continue
                await sure.wait()
                if said.pause == self._pause:
                    # Before it acts: the user may go on meanwhile.
                    self._acted_in, before = said.started, self._acted_in
                    if await self.early(text, said.started):
                        done = said.pause
                    else:
                        self._acted_in = before
            except Exception as exc:  # one command failed: the next is heard
                self.errors.append(f"heard here: {type(exc).__name__}")
