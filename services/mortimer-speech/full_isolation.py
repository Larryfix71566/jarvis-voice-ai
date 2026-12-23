"""Opt-in, on-device streaming DSP for the selected Full Isolation voice."""
from __future__ import annotations

import hashlib
import logging
import math
import os
import select
import struct
import subprocess
import time
from pathlib import Path

import numpy as np
from scipy.signal import firwin, lfilter

from tuning import EQ_BANDS, HELPER_IDS, effect_value, to_pcm

log = logging.getLogger("mortimer_speech")

MODEL_FILE = "dpdfnet8_48khz_hr.onnx"
MODEL_SHA256 = "7b3afbb260a08fe9af3d16e3bda992971be1e7e951d1dee7c2d235f5c43f5631"
RATE = 24000
BLOCK = 7680  # 320 ms
LEAD = 4800  # pitch lookahead: the helper stays this many samples behind
NORMAL_RATE = 1000  # the helper takes pace in thousandths
PIPE_SECONDS = 5
PROBE_SECONDS = 3
CAPABILITY = b"tune-1\n"
HEADER = struct.Struct("<I")
DECIMATE = firwin(63, 0.46)


class IsolationError(RuntimeError):
    """The optional local effects could not produce valid audio."""


def helper_settings(settings):
    """(arguments, rate in thousandths) for the pitch helper.

    No arguments at all when nothing differs, so today's sound runs exactly
    today's command, whichever build of the helper is installed.
    """
    if not any(key in settings for key in HELPER_IDS):
        return (), NORMAL_RATE
    rate = round(effect_value(settings, "pace") * 1000)
    return ("--cents", str(effect_value(settings, "pitch_cents")),
            "--rate-milli", str(rate),
            "--overlap", str(effect_value(settings, "overlap"))), rate


def helper_can_tune(executable: Path) -> bool:
    """Ask the installed helper whether it understands the arguments above.

    The first build ignores its arguments, so without this question a pitch
    slider would silently do nothing. That build sees end-of-input and exits.
    Asked twice before believing "no": the answer holds until the next restart,
    and one slow start on a busy Mac must not switch pitch off for that long.
    """
    for _ in range(2):
        try:
            answer = subprocess.run(
                [str(executable), "--capabilities"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=PROBE_SECONDS,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if answer.returncode == 0 and answer.stdout == CAPABILITY:
            return True
    return False


class PitchPipe:
    def __init__(self, executable: Path, stop, args=(), rate=NORMAL_RATE):
        self._stop = stop
        self._rate = rate
        self._proc = subprocess.Popen(
            [str(executable), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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

    def _output_frames(self, n):
        """Frames that n input frames become at this pace, rounded up."""
        return -(-n * 1000 // self._rate)

    def _reply_limit(self, n):
        # A flush returns the lookahead still owed plus the effect's tail.
        # At normal pace these are the block itself and 9600 frames.
        if n:
            return self._output_frames(n)
        return self._output_frames(LEAD) + max(LEAD, self._output_frames(LEAD))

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
        if count > self._reply_limit(n):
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
        self.can_tune_pitch = helper_can_tune(pitch)
        self._warned = False

    def stream(self, stop, tuning=None):
        settings = dict(tuning or {})
        if not self.can_tune_pitch and any(key in settings for key in HELPER_IDS):
            # Speak with today's pitch and pace rather than not at all.
            settings = {k: v for k, v in settings.items() if k not in HELPER_IDS}
            if not self._warned:
                self._warned = True
                log.warning("the installed pitch helper is an older build: saved pitch, "
                            "pace and smoothing are not applied until it is rebuilt")
        return IsolationStream(self._denoiser, self._pitch, stop, settings)


def _band(settings, name):
    return Filter(*_peaking(*(effect_value(settings, f"{name}_{part}")
                              for part in ("hz", "q", "db"))))


class IsolationStream:
    """One utterance. Its settings are fixed here on purpose: swapping filter
    values in the middle of a sentence can click."""

    def __init__(self, denoiser, pitch, stop, tuning=None):
        self._settings = dict(tuning or {})
        self._denoiser = denoiser
        self._pitch = pitch
        self._stop = stop
        richness, *clarity = EQ_BANDS
        self._richness = _band(self._settings, richness)
        self._decimator = Filter(DECIMATE, (1.0,))
        self._phase = 0
        self._clarity = [_band(self._settings, name) for name in clarity]

    def __enter__(self):
        self._denoiser.reset()
        args, rate = helper_settings(self._settings)
        self._pipe = PitchPipe(self._pitch, self._stop, args, rate)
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
        return to_pcm(audio, self._settings)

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
