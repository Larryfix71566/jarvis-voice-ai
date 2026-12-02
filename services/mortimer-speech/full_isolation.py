"""Opt-in, on-device streaming DSP for the selected Full Isolation voice."""
from __future__ import annotations

import hashlib
import math
import os
import select
import struct
import subprocess
import time
from pathlib import Path

import numpy as np
from scipy.signal import firwin, lfilter

MODEL_FILE = "dpdfnet8_48khz_hr.onnx"
MODEL_SHA256 = "7b3afbb260a08fe9af3d16e3bda992971be1e7e951d1dee7c2d235f5c43f5631"
RATE = 24000
BLOCK = 7680  # 320 ms
MAX_REPLY = 9600  # two pitch lookahead windows on flush
PIPE_SECONDS = 5
HEADER = struct.Struct("<I")
DECIMATE = firwin(63, 0.46)


class IsolationError(RuntimeError):
    """The optional local effects could not produce valid audio."""


class PitchPipe:
    def __init__(self, executable: Path, stop):
        self._stop = stop
        self._proc = subprocess.Popen(
            [str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0,
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self._proc.poll() is None:
            self._proc.kill()
        self._proc.wait(timeout=1)
        self._proc.stdin.close()
        self._proc.stdout.close()

    def _ready(self, fd, *, write, deadline):
        while not self._stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            readers, writers, _ = select.select(
                [] if write else [fd], [fd] if write else [], [], min(remaining, 0.05),
            )
            if readers or writers:
                return
        raise IsolationError("pitch pipe cancelled or timed out")

    def _read(self, size, deadline):
        fd = self._proc.stdout.fileno()
        result = bytearray()
        while len(result) < size:
            self._ready(fd, write=False, deadline=deadline)
            part = os.read(fd, size - len(result))
            if not part:
                raise IsolationError("pitch helper exited before producing audio")
            result.extend(part)
        return result

    def exchange(self, audio):
        n = len(audio)
        if n > BLOCK:
            raise IsolationError("pitch input exceeds the block limit")
        data = memoryview(HEADER.pack(n) + np.asarray(audio, dtype="<f4").tobytes())
        fd = self._proc.stdin.fileno()
        deadline = time.monotonic() + PIPE_SECONDS
        while data:
            self._ready(fd, write=True, deadline=deadline)
            data = data[os.write(fd, data[:512]):]
        count, = HEADER.unpack(self._read(HEADER.size, deadline))
        if count > (MAX_REPLY if n == 0 else n):
            raise IsolationError("pitch helper returned an invalid frame count")
        result = np.frombuffer(self._read(count * 4, deadline), dtype="<f4")
        if not np.all(np.isfinite(result)):
            raise IsolationError("pitch helper returned non-finite samples")
        if n == 0 and self._proc.wait(timeout=1) != 0:
            raise IsolationError("pitch helper did not finish")
        return result


def _peaking(frequency, q, db):
    gain = 10 ** (db / 40)
    omega = 2 * math.pi * frequency / RATE
    alpha = math.sin(omega) / (2 * q)
    mid = -2 * math.cos(omega)
    return (1 + alpha * gain, mid, 1 - alpha * gain), (1 + alpha / gain, mid, 1 - alpha / gain)


class Filter:
    def __init__(self, b, a):
        self._b, self._a = b, a
        self._state = np.zeros(max(len(a), len(b)) - 1)

    def run(self, samples):
        if not len(samples):
            return samples
        output, self._state = lfilter(self._b, self._a, samples, zi=self._state)
        return output


class PreparedIsolation:
    """Hold the ONNX session. The designed engine gives it one worker thread."""
    def __init__(self, voice_dir: Path, pitch: Path, *, stop):
        import sherpa_onnx as sherpa

        model = voice_dir / MODEL_FILE
        if model.is_symlink() or not model.is_file():
            raise IsolationError("approved denoiser file is missing")
        with model.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != MODEL_SHA256:
                raise IsolationError("denoiser file does not match the approved digest")
        if not pitch.is_file() or not os.access(pitch, os.X_OK):
            raise IsolationError("install the local pitch helper")
        config = sherpa.OfflineSpeechDenoiserModelConfig(
            dpdfnet=sherpa.OfflineSpeechDenoiserDpdfNetModelConfig(model=str(model)),
            provider="cpu", num_threads=1,
        )
        self._denoiser = sherpa.OnlineSpeechDenoiser(sherpa.OnlineSpeechDenoiserConfig(config))
        if self._denoiser.sample_rate != 48000:
            raise IsolationError("denoiser must run at 48 kHz")
        self._pitch = pitch
        # Prove the helper can render before marking the voice ready.
        with PitchPipe(pitch, stop) as pipe:
            pipe.exchange(np.zeros(BLOCK, dtype=np.float32))

    def stream(self, stop):
        return IsolationStream(self._denoiser, self._pitch, stop)


class IsolationStream:
    def __init__(self, denoiser, pitch, stop):
        self._denoiser = denoiser
        self._pitch = pitch
        self._stop = stop
        self._richness = Filter(*_peaking(225, 0.85, 1.9))
        self._decimator = Filter(DECIMATE, (1.0,))
        self._phase = 0
        self._clarity = [Filter(*_peaking(*params)) for params in
                         [(360, 0.85, -1.5), (2850, 0.9, 1.8), (5300, 1.1, 0.65)]]

    def __enter__(self):
        self._denoiser.reset()
        self._pipe = PitchPipe(self._pitch, self._stop)
        return self

    def __exit__(self, *exc):
        # Unlike finish(), exiting on cancellation does not send a flush frame.
        self._pipe.__exit__(*exc)
        self._denoiser.reset()

    def _decode(self, denoised):
        if denoised.sample_rate != 48000:
            raise IsolationError("unexpected denoiser output rate")
        samples = np.asarray(denoised.samples, dtype=np.float32)
        if len(samples) > BLOCK * 4 or not np.all(np.isfinite(samples)):
            raise IsolationError("invalid denoiser output")
        decimated = self._decimator.run(samples)[self._phase::2]
        self._phase = (self._phase + len(samples)) % 2
        return decimated

    def _pcm(self, audio):
        for filter_ in self._clarity:
            audio = filter_.run(audio)
        return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()

    def _pitch_blocks(self, audio):
        for start in range(0, len(audio), BLOCK):
            if self._stop.is_set():
                return
            pcm = self._pcm(self._pipe.exchange(audio[start:start + BLOCK]))
            if pcm:
                yield pcm

    def feed(self, audio):
        for start in range(0, len(audio), BLOCK):
            if self._stop.is_set():
                return
            samples = self._richness.run(audio[start:start + BLOCK])
            if not np.all(np.isfinite(samples)):
                raise IsolationError("invalid voice samples")
            yield from self._pitch_blocks(self._decode(self._denoiser.run(samples, RATE)))

    def finish(self):
        if not self._stop.is_set():
            yield from self._pitch_blocks(self._decode(self._denoiser.flush()))
        if not self._stop.is_set():
            pcm = self._pcm(self._pipe.exchange(()))
            if pcm:
                yield pcm
