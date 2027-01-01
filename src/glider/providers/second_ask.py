"""Ask a silent model again, beside the first request.

A request that hangs (a lost connection, a stuck server) used to hold a task
for the whole read timeout, 60 s. When nothing has come after a few seconds,
the same request goes out once more and the first of the two to write
something is used; the other is closed. Only one reply ever reaches the
caller, so no command can run twice."""

from __future__ import annotations

import asyncio
import copy
import time
from typing import Any, AsyncIterator, Callable

import httpx

from ..config import _is_loopback

# Nothing by now: the request is probably stuck.
SILENT_S = 5.0
# A model that thinks before its first word is silent with nothing wrong.
THINKING_S = 20.0
# Settings that keep a model from thinking, or nearly.
_QUICK = ("low", "minimal", "none", 0)


def _thinks(provider: Any) -> bool | None:
    """Whether the model thinks before its first word. None: not known."""
    vendor = str(getattr(provider, "name", "")).partition(":")[0]
    if vendor == "openrouter":  # told not to, unless the model always does
        return bool(getattr(provider, "reasoning_required", False))
    if vendor == "deepseek":
        return False  # told not to
    if vendor.startswith("gemini"):
        setting = getattr(provider, "thinking", None)
        level = getattr(provider, "thinking_level", None)
        if isinstance(setting, dict):
            level = setting.get("thinkingLevel", setting.get("thinkingBudget"))
        return None if level is None else level not in _QUICK
    effort = getattr(provider, "reasoning_effort", "")
    return effort not in _QUICK if effort else None


def _patience(provider: Any) -> float:
    """How long the first request may be silent."""
    thinks = _thinks(provider)
    if thinks is None:
        # A server that has answered is not stuck: its model may be thinking.
        thinks = getattr(getattr(provider, "timing", None), "headers_at", None) is not None
    return THINKING_S if thinks else SILENT_S


def can_ask_again(provider: Any) -> bool:
    """Only a service over the internet. A model on this computer is slow, not
    stuck, and a second request would slow it more; one that is not reached
    by a plain request (the ChatGPT app server) has no second connection."""
    base = getattr(provider, "base_url", None)
    if not base or not isinstance(base, str):
        return False
    try:
        host = httpx.URL(base).host
    except httpx.InvalidURL:
        return False
    return bool(host) and not _is_loopback(host)


class _Ask:
    """One request, read in a task of its own."""

    def __init__(self, provider: Any, messages, kwargs: dict):
        self.provider = provider
        self.chunks: asyncio.Queue = asyncio.Queue()
        self.held: list = []  # up to the first word
        self.ended = False
        self.error: Exception | None = None
        self.task = asyncio.create_task(self._read(messages, kwargs))

    async def _read(self, messages, kwargs) -> None:
        stream = self.provider.stream(messages, **kwargs)
        try:
            async for chunk in stream:
                self.chunks.put_nowait(chunk)
        except Exception as exc:
            self.error = exc
        finally:
            self.chunks.put_nowait(None)
            if (close := getattr(stream, "aclose", None)) is not None:
                await close()

    async def first(self) -> bool:
        """Wait for the first word. False: it ended or failed without one."""
        while (chunk := await self.chunks.get()) is not None:
            self.held.append(chunk)
            if not isinstance(chunk, str) or chunk.strip():
                return True
        self.ended = True
        return False

    async def rest(self) -> AsyncIterator[Any]:
        for chunk in self.held:
            yield chunk
        while not self.ended and (chunk := await self.chunks.get()) is not None:
            yield chunk
        if self.error is not None:
            raise self.error

    async def close(self) -> None:
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


def stream(
    provider: Any, messages, *, asked_again: Callable[[float], None] | None = None, **kwargs
) -> AsyncIterator[str]:
    """`provider.stream`, with a second request when the first is silent."""
    if not can_ask_again(provider):
        return provider.stream(messages, **kwargs)
    return _two(provider, messages, asked_again, kwargs)


async def _two(provider, messages, asked_again, kwargs) -> AsyncIterator[str]:
    began = time.monotonic()
    # Each request notes its times and what it learned on its own copy: two
    # at once on one object would overwrite each other's.
    asks = [_Ask(copy.copy(provider), messages, kwargs)]
    words = {asyncio.create_task(asks[0].first()): asks[0]}
    try:
        won = None
        while won is None:
            left = _patience(asks[0].provider) - (time.monotonic() - began) if len(asks) == 1 else None
            done, _ = await asyncio.wait(
                words, timeout=None if left is None else max(0.0, left), return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                ask = words.pop(task)
                # One that failed waits for the other, if there is one.
                if task.result() or not words:
                    won = ask
                    break
            if won is not None or done:
                continue
            if time.monotonic() - began < _patience(asks[0].provider):
                continue  # the server has answered meanwhile
            if asked_again is not None:
                asked_again(time.monotonic() - began)
            asks.append(_Ask(copy.copy(provider), messages, kwargs))
            words[asyncio.create_task(asks[1].first())] = asks[1]
        for ask in asks:
            if ask is not won:
                await ask.close()
        vars(provider).update(vars(won.provider))
        timing = getattr(provider, "timing", None)
        if timing is not None and hasattr(timing, "request_start"):
            timing.request_start = min(timing.request_start, began)  # what the user waited, not the second request
        async for chunk in won.rest():
            yield chunk
    finally:
        for task in words:
            task.cancel()
        await asyncio.gather(*words, *(ask.close() for ask in asks), return_exceptions=True)
