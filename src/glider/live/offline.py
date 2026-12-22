"""Live without a model: what `Ear` hears on this computer is all there is.
Numbers, the instant commands ("scroll down", "go back") and "click <name>"
work; anything else needs Gemini. The brain uses it when no Live model can be
reached (no network, a key over its limit) and a speech model is here."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator, Sequence

from ..audio import local_speech
from ..types import Frame, ToolSpec
from .base import LiveEvent


class OfflineBackend:
    name = "offline:numbers"
    model = "numbers"
    max_fps = 1.0
    audio_rate = 24_000
    prefers_crops = False
    offline = True

    def __init__(self) -> None:
        self._closed = asyncio.Event()

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        if local_speech.downloaded() is None:
            raise RuntimeError("no speech model on this computer")

    async def send_audio(self, pcm: bytes, rate: int) -> None: ...

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        return True

    async def send_text(self, text: str) -> None: ...

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None: ...

    async def events(self) -> AsyncIterator[LiveEvent]:
        await self._closed.wait()
        yield LiveEvent("closed")

    async def close(self) -> None:
        self._closed.set()


def create(model: str, config, **kw) -> OfflineBackend:
    return OfflineBackend()
