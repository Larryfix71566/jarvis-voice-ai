"""WS-44. One network-denied decoder and one ordered audio stream per session."""
from __future__ import annotations

import asyncio
import hashlib
import json
import struct
from importlib.resources import files
from pathlib import Path
from time import perf_counter

import numpy as np
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams, VADState
from pipecat.frames.frames import (
    BotStartedSpeakingFrame, BotStoppedSpeakingFrame, CancelFrame, EndFrame,
    InputAudioRawFrame, InputTransportMessageFrame, InterruptionFrame, TranscriptionFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.turns.user_stop.base_user_turn_stop_strategy import BaseUserTurnStopStrategy
from pipecat.utils.time import time_now_iso8601

from jarvis import speaker
from jarvis.bot.local_hearing_timing import NativeVadTiming
from jarvis.bot.ordinary_voice import public_utterance

WORKER = Path(__file__).resolve().parents[2] / "services/mortimer-hearing/worker.py"
VAD_HASH = "597d30b3ec076608d059477bb14cfeffdf951bf5cae370d38f65d33bbfe82004"
BLOCK = 1024  # 32 ms, 16 kHz mono Int16
RATE = 32000  # bytes per second
AUDIO, CANCEL, FINISH = range(3)
HEADER = struct.Struct(">3sBQ")


class Decoder:
    process = None

    async def start(self, root):
        if not root or not Path(root).is_absolute():
            raise ValueError("missing assets")
        root = Path(root)
        self.process = await asyncio.create_subprocess_exec(
            "/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)",
            root / "nano-env/bin/python", "-I", "-B", "-u", WORKER, root / "nano",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=8192,
            env={"PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1"})
        if await self.read() != "ready":
            raise ValueError("worker unavailable")

    async def read(self):
        text = json.loads(await self.process.stdout.readline())
        if not isinstance(text, str) or len(text) > 2048:
            raise ValueError("bad response")
        return text

    async def decode(self, pcm):
        self.process.stdin.write(struct.pack(">I", len(pcm)) + pcm)
        await self.process.stdin.drain()
        return await self.read()

    async def close(self):
        if self.process:
            if self.process.returncode is None:
                try:
                    self.process.kill()
                except ProcessLookupError:
                    pass
            await self.process.wait()


class LocalSerializer(ProtobufFrameSerializer):
    """No raw capture or client-supplied transcription enters Pipecat."""
    def __init__(self, hearing):
        super().__init__()
        self.hearing = hearing

    async def deserialize(self, data):
        if isinstance(data, bytes) and data.startswith(b"\x22"):
            frame = await super().deserialize(data)
            if isinstance(frame, InputTransportMessageFrame):
                return frame
        self.hearing.receive(data)
        return None


class LocalFinalStop(BaseUserTurnStopStrategy):
    async def process_frame(self, frame):
        if isinstance(frame, TranscriptionFrame) and frame.finalized:
            await self.trigger_user_turn_stopped()


def analyzer(stop):
    vad = SileroVADAnalyzer(params=VADParams(stop_secs=stop))
    vad.set_sample_rate(16000)
    return vad


async def hidden_speech(pcm):
    """Recheck omitted quiet lead-in at higher gain before admitting a suffix."""
    if not any(pcm):
        return False
    samples = np.frombuffer(pcm, dtype="<i2").astype(float)
    gain = min(256, 12000 / max(abs(samples)))
    data = np.rint(samples * gain).clip(-32768, 32767).astype("<i2").tobytes()
    vad = analyzer(0.2)
    try:
        for i in range(0, len(data), BLOCK):
            if await vad.analyze_audio(data[i:i + BLOCK]) == VADState.SPEAKING:
                return True
        return False
    finally:
        await vad.cleanup()


class LocalHearing(FrameProcessor):
    def __init__(self, directory, paired=True, stop_secs=2.5):
        super().__init__()
        self.directory = directory
        self.paired = paired
        self.stop_secs = max(1.6, stop_secs)  # shorter endpoints split private asides
        self.unavailable = "Local hearing requires a matching Mac client"
        self.decoder = Decoder()
        self.timing = NativeVadTiming()
        self.queue = asyncio.Queue(maxsize=256)
        self.task = None
        self.ready = self.playing = self.closed = False
        self.epoch = self.sequence = self.queued = 0
        self.reason = "Starting local hearing"
        self.verifier = None
        # Timestamps are opaque source identities. Never evict an accepted
        # identity while this hearing session can still receive its replay.
        self._emitted_finals: set[str] = set()
        self.reset_audio()

    def reset_audio(self):
        self._final_claimed = False
        self.pending = bytearray()
        self.audio = bytearray()
        self.active = self.previewed = self.interrupted = False
        self.quiet = 0
        self.blocked = False

    def invalidate(self):
        self.timing.reset()
        self.epoch += 1
        self.queued = 0
        while not self.queue.empty():
            self.queue.get_nowait()

    def fail(self, reason):
        self.ready = False
        self.reason = reason
        self.invalidate()
        if self.task and not self.task.cancelling():
            self.task.cancel()

    def receive(self, data):
        if not self.ready:
            return
        if not isinstance(data, bytes) or not HEADER.size <= len(data) <= HEADER.size + 8192:
            return self.fail("Invalid capture")
        magic, kind, seq = HEADER.unpack_from(data)
        pcm = data[HEADER.size:]
        if (magic != b"MH1" or kind not in (AUDIO, CANCEL, FINISH)
                or (kind == AUDIO) != bool(pcm) or len(pcm) % 2 or seq != self.sequence):
            return self.fail("Capture interrupted")
        self.sequence += 1
        if kind == CANCEL:
            self.invalidate()
        if self.queue.full() or self.queued + len(pcm) > 3 * RATE:
            return self.fail("Hearing overloaded")
        self.queued += len(pcm)
        self.queue.put_nowait((self.epoch, kind, pcm))

    def start_listening(self, notify):
        if not self.task and not self.closed:
            self.task = asyncio.create_task(self.run(notify))

    async def close(self):
        if self.closed:
            return
        self.closed = True
        self.fail("Disconnected")
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if (isinstance(frame, TranscriptionFrame) and frame.user_id == "local"
                and direction == FrameDirection.DOWNSTREAM):
            return await self._emit_local(frame)
        if isinstance(frame, InputAudioRawFrame):
            return
        if isinstance(frame, (CancelFrame, EndFrame)):
            await self.close()
        if isinstance(frame, InterruptionFrame) and direction == FrameDirection.DOWNSTREAM:
            self.invalidate()
        if isinstance(frame, (BotStartedSpeakingFrame, BotStoppedSpeakingFrame)):
            self.playing = isinstance(frame, BotStartedSpeakingFrame)
        await self.push_frame(frame, direction)

    async def run(self, notify):
        vad = None
        monitor = None
        try:
            self.reason = self.unavailable
            if not self.paired:
                return
            self.reason = "Local model or worker unavailable"
            asset = files("pipecat.audio.vad.data").joinpath("silero_vad.onnx")
            if hashlib.sha256(asset.read_bytes()).hexdigest() != VAD_HASH:
                return
            vad = analyzer(self.stop_secs)
            async with asyncio.timeout(45):
                await self.decoder.start(self.directory)
            monitor = asyncio.create_task(self.watch_worker())
            self.ready = True
            self.reason = "Local hearing stopped"
            await notify()
            epoch = self.epoch
            while True:
                current, kind, pcm = await self.queue.get()
                self.queued -= len(pcm)
                if current != epoch:
                    epoch = current
                    self.reset_audio()
                    vad.set_sample_rate(16000)
                    vad._model.reset_states()  # pinned Pipecat 1.4
                if kind == AUDIO:
                    await self.feed(vad, pcm, epoch)
                elif kind == FINISH:
                    if self.active:
                        self.audio.extend(self.pending)
                        await self.finalize(epoch)
                    self.reset_audio()
                    vad.set_sample_rate(16000)
                    vad._model.reset_states()
        except TimeoutError:
            self.reason = "Local recognition timed out"
        except Exception:
            # No worker, decoder or transcript text in logs or status.
            if self.ready:
                self.reason = "Local recognition failed"
        finally:
            self.ready = False
            self.invalidate()
            self.reset_audio()
            if monitor:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
            await self.decoder.close()
            if vad:
                await vad.cleanup()
            if not self.closed:
                await notify()

    async def watch_worker(self):
        await self.decoder.process.wait()
        if self.ready:
            self.fail("Local worker exited")

    async def feed(self, vad, pcm, epoch):
        self.pending.extend(pcm)
        while len(self.pending) >= BLOCK and self.epoch == epoch:
            block = bytes(self.pending[:BLOCK])
            del self.pending[:BLOCK]
            state = await vad.analyze_audio(block)
            self.audio.extend(block)
            if not self.active:
                if state == VADState.QUIET:
                    self.quiet += 1
                if state != VADState.SPEAKING:
                    # Check the discarded history in overlapping windows.
                    if len(self.audio) >= 6 * RATE:
                        if await hidden_speech(bytes(self.audio)):
                            self.blocked = True
                        del self.audio[:-2 * RATE]
                    continue
                self.timing.reset()
                self.active = True
                self._final_claimed = False
                onset = max(0, len(self.audio) - 16 * BLOCK)
                omitted = bytes(self.audio[:onset])
                del self.audio[:onset]
                self.blocked = self.blocked or self.quiet < 10 or await hidden_speech(omitted)
            if len(self.audio) > 19 * RATE:
                raise ValueError("turn too long")
            if state == VADState.QUIET:
                await self.finalize(epoch, vad_stopped_at=perf_counter())
                self.audio.clear()
                self.active = self.previewed = self.interrupted = False
                self.blocked = False
                self.quiet = 10  # the endpoint itself includes at least 1.6 s of quiet
            elif self.playing and not self.previewed and len(self.audio) >= 40 * BLOCK and not self.blocked:
                self.previewed = True
                # No provisional text ever reaches an aggregator, tool or log.
                if self.epoch == epoch and await self.verified(bytes(self.audio)) and self.epoch == epoch:
                    preview = await asyncio.wait_for(self.decoder.decode(bytes(self.audio)), 4)
                    if self.epoch == epoch and self.playing and self.stop_command(preview):
                        self.interrupted = True
                        await self.broadcast_interruption()

    @staticmethod
    def stop_command(text):
        return text.lower().strip(".!? ") in {"stop speaking", "please stop", "stop talking"}

    async def verified(self, pcm):
        if self.verifier is None:
            return True
        state, encoder, profile = self.verifier
        _, score = await asyncio.to_thread(speaker.windowed_score, pcm, 16000, encoder, profile)
        state.turn_id += 1
        state.scores = {state.turn_id: score}
        state.speech_secs = {state.turn_id: len(pcm) / RATE}
        return score is not None and score >= speaker.threshold()

    async def _emit_local(self, frame, vad_stopped_at=None):
        # A stop callback runs after the input hooks. Filter replays before
        # they can add words or mint a second request. Never compare text.
        stamp = frame.timestamp
        if (not frame.finalized or not isinstance(stamp, str) or not stamp.strip()
                or len(stamp) > 128 or stamp in self._emitted_finals):
            return
        self._emitted_finals.add(stamp)
        if vad_stopped_at is not None:
            self.timing.arm(frame.timestamp, vad_stopped_at)
        await self.push_frame(frame)

    async def finalize(self, epoch, *, vad_stopped_at=None):
        if self.epoch != epoch or self.blocked or self._final_claimed:
            return
        # Claim the active audio before the first await. A second endpoint
        # for this buffer must not generate another timestamp.
        if self.active:
            self._final_claimed = True
        if not await self.verified(bytes(self.audio)) or self.epoch != epoch:
            return
        text = await asyncio.wait_for(self.decoder.decode(bytes(self.audio)), 5)
        if self.epoch != epoch or not text:
            return
        if self.stop_command(text):
            if self.playing and not self.interrupted:
                await self.broadcast_interruption()
        # Masking and any question for Larry happen at the aggregator.
        elif public_utterance(text, self.holder).level == "approved_external":
            frame = TranscriptionFrame(text, "local", time_now_iso8601(), finalized=True)
            await self._emit_local(frame, vad_stopped_at)
        else:
            await self.refuse()
