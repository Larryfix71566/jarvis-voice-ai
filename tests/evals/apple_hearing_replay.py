"""WS-44: replay computer-spoken sentences through the real hearing path.

Real parts: Silero, the macOS recogniser (services/mortimer-hearing/setup_apple.sh)
and the turn rules build_pipeline uses. No microphone, no network, no model.
Run on the Mac:  python -m tests.evals.apple_hearing_replay
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    BotStartedSpeakingFrame, BotStoppedSpeakingFrame, InputAudioRawFrame, InterruptionFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair, LLMUserAggregatorParams,
)
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.turns.user_start import MinWordsUserTurnStartStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from jarvis.bot.apple_hearing import AppleSpeechSTTService
from jarvis.bot.local_hearing import LocalFinalStop
from jarvis.bot.pipeline import STT_KEYTERMS

STOP_SECS = 2.5  # JARVIS_VAD_STOP_SECS default
SENTENCES = [
    "Show me the weather for tomorrow, then put it on the other display.",
    "Yes.",
    "Remind me at nine to call the support line, and after that ask the developer to look "
    "at the display code, check the logs from this morning, and tell me what changed.",
]


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower().replace("nine", "9"))


def speak(text: str, folder: Path) -> bytes:
    path = folder / "clip.wav"
    subprocess.run(["/usr/bin/say", "-o", str(path), "--data-format=LEI16@16000", text], check=True)
    with wave.open(str(path)) as clip:
        return clip.readframes(clip.getnframes())


class Ear(FrameProcessor):
    """After the recogniser: notes interruptions and stands in for playback."""

    def __init__(self):
        super().__init__()
        self.interrupted_at: float | None = None

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, InterruptionFrame) and self.interrupted_at is None:
            self.interrupted_at = time.perf_counter()
        await self.push_frame(frame, direction)


async def main() -> int:
    stt = AppleSpeechSTTService(terms=STT_KEYTERMS)
    context = LLMContext()
    pair = LLMContextAggregatorPair(context, user_params=LLMUserAggregatorParams(
        user_turn_strategies=UserTurnStrategies(
            start=[MinWordsUserTurnStartStrategy(min_words=2)], stop=[LocalFinalStop()])))
    turns: list[tuple[float, str]] = []

    @pair.user().event_handler("on_user_turn_stopped")
    async def stopped(_aggregator, _strategy, message):
        turns.append((time.perf_counter(), message.content))

    ear = Ear()
    task = PipelineTask(Pipeline([
        VADProcessor(vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=STOP_SECS))),
        stt, ear, pair.user()]), params=PipelineParams(audio_in_sample_rate=16000),
        cancel_on_idle_timeout=False)
    run = asyncio.create_task(PipelineRunner(handle_sigint=False).run(task))
    due = time.perf_counter()

    async def play(pcm: bytes):
        nonlocal due
        due = max(due, time.perf_counter())
        for i in range(0, len(pcm), 640):
            await task.queue_frame(InputAudioRawFrame(pcm[i:i + 640].ljust(640, b"\0"), 16000, 1))
            due += 0.02
            await asyncio.sleep(max(0, due - time.perf_counter()))

    def quiet(seconds: float) -> bytes:
        return b"\0" * (int(seconds * 16000) * 2)

    async with asyncio.timeout(20):
        while not stt.ready:
            if stt.reason != "Starting hearing":
                print("FAIL", stt.reason)
                return 1
            await asyncio.sleep(0.05)
    failed = 0
    with tempfile.TemporaryDirectory() as folder:
        await play(quiet(1))
        for sentence in SENTENCES:
            pcm, before = speak(sentence, Path(folder)), len(turns)
            await play(pcm)
            ended = time.perf_counter()
            await play(quiet(STOP_SECS + 1.5))
            got = turns[before:]
            ok = len(got) == 1 and words(got[0][1]) == words(sentence)
            failed += not ok
            wait = f"{got[0][0] - ended:.2f} s after the last word" if got else "no turn"
            print("ok  " if ok else "FAIL", f"{len(pcm) / 32000:4.1f} s of speech, {len(got)} turn, {wait}")
        # A pause shorter than the stop window must stay one turn.
        before = len(turns)
        await play(speak("Remind me tomorrow morning", Path(folder)) + quiet(1.8))
        await play(speak("to call the support line.", Path(folder)) + quiet(STOP_SECS + 1.5))
        ok = len(turns) - before == 1
        failed += not ok
        print("ok  " if ok else "FAIL", f"1.8 s pause inside a sentence, {len(turns) - before} turn")
        # Talking over the reply.
        await pair.user().queue_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
        await asyncio.sleep(0.1)
        ear.interrupted_at, before, started = None, len(turns), time.perf_counter()
        await play(speak("Stop, show me the calendar instead please.", Path(folder)))
        await pair.user().queue_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
        await play(quiet(STOP_SECS + 1.5))
        ok = ear.interrupted_at is not None and len(turns) - before == 1
        failed += not ok
        print("ok  " if ok else "FAIL", "talking over the reply, interrupted after "
              + (f"{ear.interrupted_at - started:.2f} s" if ear.interrupted_at else "never"))
    await task.cancel()
    await asyncio.gather(run, return_exceptions=True)
    print("PASS" if not failed else f"{failed} FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
