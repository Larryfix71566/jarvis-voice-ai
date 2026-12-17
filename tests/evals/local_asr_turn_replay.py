"""Replay synthetic ASR previews through the bot's two turn-start strategies."""
import argparse
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

from pipecat.frames.frames import BotStartedSpeakingFrame, InterimTranscriptionFrame
from pipecat.turns.user_start.min_words_user_turn_start_strategy import MinWordsUserTurnStartStrategy

from jarvis.bot.speaker_gate import GateState, SpeakerVerifiedMinWordsTurnStartStrategy
from tests.evals.local_asr_dev import require_denied_network


async def replay(previews, score):
    if score == "off":
        strategy = MinWordsUserTurnStartStrategy(min_words=2)
    else:
        gate = GateState(turn_id=1)
        if score == "enrolled":
            gate.scores[1] = 1.0
        strategy = SpeakerVerifiedMinWordsTurnStartStrategy(gate, min_words=2)
    started = AsyncMock()
    strategy.trigger_user_turn_started = started
    strategy.trigger_reset_aggregation = AsyncMock()
    await strategy.process_frame(BotStartedSpeakingFrame())
    for item in previews:
        await strategy.process_frame(InterimTranscriptionFrame(item["recognized"], "synthetic", "t"))
        if started.await_count:
            return {"ready_seconds": item["ready_seconds"], "text": item["recognized"]}
    return None


async def main(path):
    require_denied_network()
    payload = json.loads(path.read_text())
    row, = [row for row in payload["cases"] if row["condition"] == "barge_in"]
    return {"model": payload["model"], "scope": "SDK turn-start callback; no physical playback",
            "cases": {score: await replay(row["previews"], score)
                      for score in ("off", "enrolled", "missing")}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    print(json.dumps(asyncio.run(main(parser.parse_args().receipt)), indent=2))
