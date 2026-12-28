"""A small, session-local recognizer for repeated short commands.

Keep two examples of a phrase, as normalized frequency bands, never PCM.
Both must agree closely with a new example. Only the reversible phrases
below can move in the pause. The usual recognizer still checks every one.
Other matches only prepare a read, never authorize a click or a keypress.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from .learned import plain

REPEAT = frozenset({"scroll down", "scroll up", "next tab", "previous tab", "show grid", "show numbers"})
PREPARE = frozenset({"open the find bar", "find on page", "go back", "go forward", "click the search button"})


@dataclass
class Sound:
    frames: int
    bands: Any

    def matches(self, other: Sound) -> bool:
        if abs(other.frames - self.frames) > self.frames * 0.12:
            return False
        # Check every quarter too. "Scroll up" shares most of its start
        # with "scroll down". Never guess from the common prefix alone.
        delta = (self.bands - other.bands) ** 2
        return bool(delta.mean() < 0.045 and delta.reshape(4, -1).mean(axis=1).max() < 0.09)


def features(pcm: bytes) -> Sound | None:
    """24 kHz PCM to a small time-normalized log spectrum. Optional numpy
    ships with local speech. No other model, files or service needed."""
    if not 12_000 <= len(pcm) <= 144_000:
        return None
    import numpy as np

    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(audio, 480)[::240]
    energy = np.mean(frames**2, axis=1)
    peak = np.max(energy)
    if peak < 100**2:
        return None
    voiced = np.flatnonzero(energy > peak * 0.003)
    frames = frames[voiced[0] : voiced[-1] + 1]
    if not 25 <= len(frames) <= 200:
        return None
    power = abs(np.fft.rfft(frames * np.hanning(480), axis=1)[:, 1:161]) ** 2
    bands = power.reshape(len(frames), 32, 5).sum(axis=2)
    bands = np.log1p(bands / (np.max(bands) * 1e-4 + 1))
    scale = bands.std()
    if scale < 0.1:
        return None
    # Average nearby frames before resampling so a small timing shift
    # doesn't change a whole column of the example.
    smooth = (bands[:-2] + bands[1:-1] + bands[2:]) / 3
    sample = smooth[np.linspace(0, len(smooth) - 1, 32).round().astype(int)]
    return Sound(len(frames), ((sample - bands.mean()) / scale).astype(np.float32))


class Commands:
    def __init__(self):
        self.examples: dict[str, list[Sound]] = {}
        self.pending: tuple[int, Sound] | None = None

    async def recognize(self, pause: int, pcm: bytes) -> str:
        try:
            sound = await asyncio.to_thread(features, pcm)
        except Exception:
            return ""  # missing optional runtime or unsupported audio
        if sound is None:
            return ""
        self.pending = pause, sound
        choices = []
        for phrase, pair in self.examples.items():
            hits = sum(sound.matches(example) for example in pair)
            if hits:
                choices.append((phrase, hits))
        if len(choices) == 1 and choices[0][1] == 2:
            return choices[0][0]
        return ""

    def finish(self, pause: int, text: str) -> None:
        """Only remember an uninterrupted, recognized complete command."""
        if self.pending is None or self.pending[0] != pause:
            return
        _, sound = self.pending
        self.pending = None
        phrase = plain(text)
        if phrase in REPEAT or phrase in PREPARE:
            self.examples[phrase] = [*self.examples.get(phrase, [])[-1:], sound]

    def clear(self) -> None:
        self.pending = None
        self.examples.clear()
