"""Is it a voice? Silero VAD (MIT, silero_vad.LICENSE beside it) on the CPU.

EnergyVAD goes by loudness, so a fan that speeds up, keys being typed or a
chair keep a command open until they stop. This only takes away: a sound is
speech when it is loud enough, as before, and was like a voice a moment ago.
Without ONNX Runtime, or when the model fails, loudness decides alone."""

from __future__ import annotations

import time
from pathlib import Path

MODEL = Path(__file__).with_name("silero_vad_16k.onnx")
FRAME = 512  # samples at 16 kHz the model takes, after 64 of the frame before
CONTEXT = 64
VOICE = 0.25  # low: a soft voice lost is worse than a noise let through
HOLD_S = 0.10  # between two syllables, and for the frame still being filled
SLOW_S = 0.010  # a frame holds 32 ms: slower than this, on average, is no help


class VoiceGate:
    """Takes 24 kHz PCM16, as the microphone sends it."""

    def __init__(self, session, np):
        self.session, self.np = session, np
        # 24 to 16 kHz: twice the samples, nothing above 7.5 kHz, every third.
        n = np.arange(49) - 24
        taps = np.sinc(n * 7500 / 24000) * np.hamming(49)
        self.taps = (taps / taps.sum() * 2).astype(np.float32)
        self.ok = True
        self.runs, self.spent = 0, 0.0
        self._reset()

    def _reset(self) -> None:
        np = self.np
        self.tail = np.zeros(48, np.float32)
        self.skip = 0
        self.rest = np.zeros(0, np.float32)
        self.context = np.zeros(CONTEXT, np.float32)
        self.state = np.zeros((2, 1, 128), np.float32)
        self.since = HOLD_S + 1  # seconds of sound since the last voice

    @classmethod
    def load(cls) -> VoiceGate | None:
        try:
            import numpy as np
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = options.inter_op_num_threads = 1
            options.log_severity_level = 3
            gate = cls(ort.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"]), np)
            gate.voice(b"\0" * 4800)  # the first run is the slow one
            gate.runs, gate.spent = 0, 0.0
            gate._reset()
            return gate if gate.ok else None
        except Exception:
            return None

    def voice(self, pcm: bytes) -> bool:
        """Whether a voice is in this sound, or was a moment before."""
        if not self.ok:
            return True
        np = self.np
        try:
            x = np.frombuffer(pcm[: len(pcm) // 2 * 2], "<i2").astype(np.float32) / 32768
            up = np.zeros(len(x) * 2, np.float32)
            up[::2] = x
            line = np.concatenate([self.tail, up])
            self.tail = line[-48:]
            y = np.convolve(line, self.taps, "valid")
            self.rest = np.concatenate([self.rest, y[self.skip :: 3]])
            self.skip = (self.skip - len(y)) % 3
            self.since += len(x) / 24000
            while len(self.rest) >= FRAME:
                frame, self.rest = self.rest[:FRAME], self.rest[FRAME:]
                if self._run(frame) >= VOICE:
                    self.since = len(self.rest) / 16000
        except Exception:
            self.ok = False
            return True
        return self.near

    @property
    def near(self) -> bool:
        """A voice was there a moment ago, as far as this can tell."""
        return not self.ok or self.since <= HOLD_S

    def _run(self, frame) -> float:
        np, began = self.np, time.perf_counter()
        given = np.concatenate([self.context, frame])[None]
        out, self.state = self.session.run(None, {"input": given, "state": self.state, "sr": np.array(16000, np.int64)})
        self.context = frame[-CONTEXT:]
        self.runs, self.spent = self.runs + 1, self.spent + time.perf_counter() - began
        if self.runs >= 100:
            self.ok = self.spent / self.runs < SLOW_S
            self.runs, self.spent = 0, 0.0
        return float(out.reshape(-1)[0])
