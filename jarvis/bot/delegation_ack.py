"""Local acknowledgement at the accepted voice boundary, with one audible preamble."""
from __future__ import annotations

import os
import re
from dataclasses import replace

from pipecat.frames.frames import (
    CancelFrame, EndFrame, InterruptionFrame, LLMFullResponseEndFrame,
    LLMFullResponseStartFrame, LLMTextFrame, TTSSpeakFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from jarvis.bot.providers import DEFAULT_LOCAL_TTS_URL, is_local_tts, settings_tts_provider
from jarvis.bot.route_status import place_for_url
from jarvis.prompts import LOCAL_ACK_SENTENCE

ACK_RESPONSE = "mortimer_local_ack_response"


def local_ack_enabled(settings) -> bool:
    return (os.environ.get("JARVIS_LOCAL_ACK_ENABLED", "").strip().lower() in {"1", "true", "yes"}
            and is_local_tts(settings_tts_provider(settings))
            and place_for_url(getattr(settings, "jarvis_local_tts_url", None) or DEFAULT_LOCAL_TTS_URL)[1])


# Only match standalone progress sentences. Preserve a substantive clause, even
# when it starts with a similar word ("Checking accounts earn interest.").
_PROGRESS = re.compile(
    r"(?:one moment(?:,? (?:please|checking [^.!?;,]{1,70} now))?|"
    r"checking(?: (?:both|that|your disk|the repository|(?:[\w -]+[’']s )?weather) now)?|"
    r"saving that now|setting (?:that|your) reminder now|"
    r"two independent tasks, so i'll run both at once|i'm on it|"
    r"let me check(?: that)?|i'll check(?: that)?)", re.I)
_STARTS = ("one moment", "checking", "saving ", "setting ",
           "two independent tasks", "i'm on it", "let me check", "i'll check")
_STOP = {"stop", "stop talking", "stop speaking", "quiet", "be quiet", "cancel", "never mind"}


class LocalAcknowledgement(FrameProcessor):
    """One instance per voice session, immediately before the selected local TTS."""
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.acknowledged_sequence = 0
        self._prefix = None
        self._parts = []

    async def accept(self, request, text):
        if (request.sequence <= self.acknowledged_sequence or request.task_stop
                or request.input_user_id.startswith(("typed:", "approval:"))
                or text.strip(" .?!").casefold() in _STOP):
            return
        self.acknowledged_sequence = request.sequence
        # push_frame queues to TTS's worker. It never awaits synthesis or playback.
        await self.push_frame(TTSSpeakFrame(LOCAL_ACK_SENTENCE, append_to_context=False))

    def _reset(self, enabled=False):
        self._prefix = "" if enabled else None
        self._parts.clear()

    async def _release(self, muted_chars):
        for part in self._parts:
            if muted_chars <= 0:
                await self.push_frame(part)
                continue
            length = min(muted_chars, len(part.text))
            # skip_tts retains the complete model reply for provenance/context.
            if length < len(part.text):
                rest = replace(part, text=part.text[length:])
                rest.append_to_context = part.append_to_context
                rest.skip_tts = part.skip_tts
                rest.metadata.update(part.metadata)
                part.text = part.text[:length]
            else:
                rest = None
            part.skip_tts = True
            await self.push_frame(part)
            if rest is not None:
                await self.push_frame(rest)
            muted_chars -= length
        self._reset()

    async def _drain(self, final=False):
        raw = self._prefix
        normalized = raw.lstrip().casefold().replace("’", "'")
        if not final and len(raw) < 120 and any(s.startswith(normalized) for s in _STARTS):
            return
        # Only delay a plausible leading preamble, bounded even on a malformed stream.
        possible = normalized.startswith(_STARTS)
        match = re.search(r"[.!?\n]", raw)
        if possible and not match and not final and len(raw) < 120:
            return
        end = match.end() if match else len(raw)
        sentence = raw[:end].strip().rstrip(".!?").strip().replace("’", "'")
        await self._release(end if _PROGRESS.fullmatch(sentence) else 0)

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM:
            if isinstance(frame, LLMFullResponseStartFrame):
                self._reset(bool(frame.metadata.get(ACK_RESPONSE)))
            elif isinstance(frame, (InterruptionFrame, EndFrame, CancelFrame)):
                self._reset()
            elif isinstance(frame, LLMTextFrame) and frame.text and self._prefix is not None:
                self._parts.append(frame)
                self._prefix += frame.text
                await self._drain()
                return
            elif isinstance(frame, LLMFullResponseEndFrame) and self._prefix is not None:
                await self._drain(final=True)
        await self.push_frame(frame, direction)
