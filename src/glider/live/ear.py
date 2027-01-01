"""Hears short commands on this computer while Live runs: "show numbers", a
number. Speech ends about half a second before the model answers it, and a
number then needs no model at all. Uses the speech model the user already
downloaded for push to talk; without one, Live's own model hears them.

An utterance ends after `HANGOVER_MS` of silence. Transcribing starts sooner,
in the first short pause, so the words are there when it ends. And what can be
undone (early.py) is done `ACT_MS` into the silence. If the user was not done,
the whole utterance follows, and `Early` puts it right.

Measured on 27 Dec 2026 with 7 computer voices, 336 clips: a look after 120 ms
reads a command nearly as well as one after 400, and 200 ms of silence never
fell where a phrase was cut to another command. The user's own "scroll down
... a bit more" does pause for 480 ms, so everything else waits."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable

from .. import web_targets
from ..audio import local_speech
from ..audio.utterance import SILENCE_DBFS, is_stop
from ..audio.vad import EnergyVAD, rms_dbfs
from ..audio.voice_gate import VoiceGate
from . import cursor, desktops, everyday, fast, glide, learned, numbers, scroll, shot, tabs, windows

# A command is short. Longer speech is for the model and is not transcribed.
MAX_S = 6.0
# Match the normal speech endpoint. The recording "scroll down ... a bit
# more" has 480 ms of quiet before the qualifier. Recognize during that gap.
HANGOVER_MS = 500
LOOK_MS, ACT_MS = 120, 200
REPEAT_MS = 180  # only a close match to two complete reversible commands
# Live has time for extra trailing audio before the endpoint: what goes by its
# last letter, or by a name, or was no command yet ("show grid", 4 times in 28)
# is read again with more of it, and so is all when nothing is done early.
LIVE_PAUSE_MS = 240
RATE = 24_000


def short_command(text: str) -> bool:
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
        or everyday.command(text)
        or windows.command(text)
    ):
        return True
    return names_control(text)


def names_control(text: str) -> bool:
    """ "Click the Search button"."""
    req = web_targets.request(text)
    return bool(req and req.role and not req.scope and not req.x_only)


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
    transcription. `careful(text)`: one that goes by its last sound, which a
    cut after 120 ms got wrong twice in 56 clips: it is read again first.
    `began()`: the user starts to speak."""

    def __init__(
        self,
        heard: Callable[[str, float], Awaitable[None]],
        now: Callable[[], float],
        transcribe,
        *,
        early: Callable[[str, float], Awaitable[bool]] | None = None,
        knows: Callable[[str], bool] = short_command,
        careful: Callable[[str], bool] = lambda text: False,
        began: Callable[[], None] | None = None,
    ):
        self.heard, self.now = heard, now
        self.transcribe = transcribe
        self.early, self.knows, self.careful, self.began = early, knows, careful, began
        self.vad = EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS)
        self.started_t = float("-inf")  # when the user last began to speak
        self.starts = 0  # and how often they have
        self.errors: list[str] = []
        self.gate: VoiceGate | None = None  # tells a voice from a noise, once it is loaded
        self.load_gate: Callable[[], VoiceGate | None] | None = None
        self.q: asyncio.Queue[_Said] = asyncio.Queue(maxsize=4)
        self.early_enabled = True
        self._ready = False
        self._discard = False
        self._current: asyncio.Task | None = None
        self._pause = 0  # counts the pauses; sound after one ends it
        self._still = 0  # samples since the last sound
        self._quiet = False  # real quiet came in this pause
        self._looks = 0  # taken in this pause
        self._sure = asyncio.Event()  # it has lasted ACT_MS, or is over
        self._repeat = asyncio.Event()
        self.commands: fast.Commands | None = None
        self.prepare: Callable[[str, float], None] | None = None
        self.invalidate: Callable[[], None] | None = None
        self._acted_in = float("-inf")  # the utterance (its start) something was done in early
        self._read = -1, ""  # the pause last read, and its words
        self._done = -1  # the pause last acted in

    def accelerate(self, prepare, invalidate) -> None:
        self.vad.pre_roll_ms = 400
        # With 40 ms packets a 500 ms endpoint takes 13 packets (520 ms).
        # Keep the same guard with 20 ms packets. At exactly 500 ms the
        # recorded "scroll down ... a bit more" can split in two.
        self.vad.hangover_ms = 520
        if self.early_enabled:
            self.commands = fast.Commands()
            self.prepare, self.invalidate = prepare, invalidate

    @classmethod
    def local(cls, heard, now) -> Ear | None:
        """None when no speech model can run here."""
        spec = local_speech.downloaded()
        if spec is None:
            return None
        ear = cls(heard, now, local_speech.LocalTranscription(spec, "en").transcribe)
        ear.load_gate = VoiceGate.load
        return ear

    def feed(self, pcm: bytes) -> None:
        """Microphone PCM16 at 24 kHz; returns at once."""
        for ev in self.vad.feed(pcm, emit_speech=False):
            if ev.kind == "start":
                self._speaks()
                self.started_t = self.now()
                self.starts += 1
                self._discard = False
                if self.began is not None:
                    self.began()
            elif ev.kind == "end":
                if self._sounds(pcm):
                    self._speaks()
                self._sure.set()
                # What was done early has to be put right, however long it got.
                if len(ev.pcm) <= MAX_S * RATE * 2 or self._acted_in == self.started_t:
                    self._put(_Said(ev.pcm, self.started_t, self._pause, True))
                return
        if self._ready and self.early_enabled and self.vad.utterance_s:
            self._listen(pcm)

    def _listen(self, pcm: bytes) -> None:
        """Look at what was said so far in a pause."""
        if not self.vad.silent_ms or self._sounds(pcm):
            if self._still:
                self._speaks()
            return
        self._quiet = self._quiet or not self._loud(pcm)
        self._still += len(pcm) // 2
        still = self._still * 1000 / RATE
        first = LOOK_MS if self.early is not None else LIVE_PAUSE_MS
        # Halving the packet length also removes up to 20 ms of trailing
        # audio. Restore it on both reads: without it the local model can
        # mishear a repeated "scroll down" twice, forcing a third pass.
        look = (LIVE_PAUSE_MS if self._looks else first) + (20 if self.commands is not None else 0)
        if still >= look and self._looks < (1 if self.early is None else 2):
            self._looks += 1
            if self.vad.utterance_s <= MAX_S:
                self._put(_Said(self.vad.utterance(), self.started_t, self._pause, False, again=self._looks > 1))
        if self.commands is not None and still >= REPEAT_MS:
            self._repeat.set()
        if still >= ACT_MS:
            self._sure.set()

    def _loud(self, pcm: bytes) -> bool:
        """Above the room, though maybe below a voice."""
        return rms_dbfs(pcm) > max(SILENCE_DBFS + 3, self.vad.noise_db + 6)

    def _sounds(self, pcm: bytes) -> bool:
        """A soft last word, said after some quiet: they were not done. Before
        any quiet it is the end of the word before."""
        return self._quiet and self._loud(pcm) and (self.gate is None or self.gate.near)

    def _speaks(self) -> None:
        if self.invalidate is not None:
            self.invalidate()
        if self.commands is not None:
            self.commands.pending = None
            self._repeat.set()
            self._repeat = asyncio.Event()
        self._pause += 1
        self._still = self._looks = 0
        self._quiet = False
        self._sure.set()  # whoever waits in the old pause sees that it is over
        self._sure = asyncio.Event()

    def _put(self, said: _Said) -> None:
        if not self._discard and not self.q.full():
            self.q.put_nowait(said)

    def discard(self) -> asyncio.Task | None:
        """Stop also discards the unfinished sentence and any queued audio.
        Keep the VAD open so its tail cannot become a new command."""
        self._discard = True
        self.vad.discard_until_end()
        self._speaks()
        while not self.q.empty():
            self.q.get_nowait()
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
        if self.load_gate is not None:
            self.gate = await asyncio.to_thread(self.load_gate)
            self.vad.voice = self.gate.voice if self.gate is not None else None
        self._ready = True
        try:
            while True:
                said = await self.q.get()
                self._current = asyncio.create_task(self._work(said))
                try:
                    await asyncio.gather(self._current)
                except asyncio.CancelledError:
                    # Stop cancels one request. Closing Live cancels this worker too.
                    worker = asyncio.current_task()
                    if worker is not None and worker.cancelling():
                        raise
                finally:
                    self._current = None
        finally:
            self._ready = False
            self.discard()
            if self.commands is not None:
                self.commands.clear()

    async def _first(self, said: _Said, commands: fast.Commands) -> str:
        """Run both recognizers together. A guess never becomes the transcript.
        If speech continues, Early.went_on reconciles the whole request."""
        check = asyncio.create_task(self.transcribe(said.pcm, RATE))
        repeat = self._repeat
        try:
            guess = await commands.recognize(said.pause, said.pcm)
            if guess and said.pause == self._pause and not check.done():
                if guess in fast.REPEAT and self.early is not None:
                    await repeat.wait()
                    if said.pause == self._pause and not check.done():
                        before, self._acted_in = self._acted_in, said.started
                        if await self.early(guess, said.started):
                            text = await check or ""
                            if learned.plain(text) == guess:
                                self._done = said.pause
                            elif self.knows(text):
                                # Do not learn a contradictory match. An unknown
                                # first look still gets the ordinary second look.
                                commands.clear()
                            return text
                        self._acted_in = before
                elif self.prepare is not None:
                    # Leave the read fresh enough for the final check, even
                    # for a name that needs two passes through local speech.
                    await self._sure.wait()
                    if said.pause == self._pause and not check.done():
                        self.prepare(guess, said.started)
            return await check or ""
        finally:
            if not check.done():
                check.cancel()
            await asyncio.gather(check, return_exceptions=True)

    async def _work(self, said: _Said) -> None:
        if said.ended and self.commands is not None and self._read[0] == said.pause:
            self.commands.finish(said.pause, self._read[1])
        if self._done == said.pause or not said.ended and said.pause != self._pause:
            return  # done already, or they went on: the rest is coming
        read, text = self._read
        read = read == said.pause
        if said.again and read and self.knows(text) and not self.careful(text):
            return
        sure = self._sure
        if not (said.ended and read and self.knows(text)):
            try:
                if self.commands is not None and not said.ended and not said.again:
                    text = await self._first(said, self.commands)
                else:
                    text = await self.transcribe(said.pcm, RATE) or ""
            except Exception as exc:
                self.errors.append(f"local speech: {type(exc).__name__}")
                return
            self._read = said.pause, text
        task = asyncio.current_task()
        if self._done == said.pause or not text.strip() or task is None or task.cancelling():
            return
        try:
            if said.ended:
                await self.heard(text, said.started)
            elif self.early is not None:
                if self.prepare is not None and self._pause == said.pause:
                    self.prepare(text, said.started)
                await sure.wait()
                if said.pause != self._pause:
                    return
                # Before it acts: the user may go on meanwhile.
                before, self._acted_in = self._acted_in, said.started
                if await self.early(text, said.started):
                    self._done = said.pause
                else:
                    self._acted_in = before
        except Exception as exc:  # one command failed: the next is heard
            self.errors.append(f"heard here: {type(exc).__name__}")
