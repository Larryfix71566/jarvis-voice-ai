"""Thin pipecat TTS client for the local speech service (WS-44 item E).

The service (services/mortimer-speech) runs Kokoro in its own process and
environment; this class only POSTs text and turns the streamed raw PCM
(16-bit mono, 24000 Hz) into TTSAudioRawFrame frames. The bot never imports
kokoro or any numpy-2 code.

Barge-in: pipecat cancels the run_tts generator on interruption. Leaving the
`async with` closes the HTTP connection, which the service sees as a hang-up
and stops synthesizing. A failure yields one ErrorFrame, never an exception.
"""
from __future__ import annotations

from collections.abc import AsyncGenerator

import aiohttp
from loguru import logger

from pipecat.audio.utils import create_stream_resampler
from pipecat.frames.frames import ErrorFrame, Frame, TTSAudioRawFrame
from pipecat.services.tts_service import TTSService

SERVICE_SAMPLE_RATE = 24000
CONNECT_TIMEOUT_S = 5.0


class LocalSpeechTTSService(TTSService):
    def __init__(self, *, base_url: str, voice: str, speed: float | None = None, **kwargs):
        super().__init__(push_start_frame=True, push_stop_frames=True, **kwargs)
        self._base_url = base_url.rstrip("/")
        self._voice = voice
        self._speed = speed
        self._resampler = create_stream_resampler()

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        payload: dict = {"text": text, "voice": self._voice}
        if self._speed is not None:
            payload["speed"] = self._speed
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=CONNECT_TIMEOUT_S)
        carry = b""  # a chunk may split a 16-bit sample; keep the odd byte
        try:
            await self.start_tts_usage_metrics(text)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(f"{self._base_url}/synthesize", json=payload) as resp:
                    if resp.status != 200:
                        detail = (await resp.text())[:200]
                        yield ErrorFrame(
                            error=f"Local speech service returned {resp.status}: {detail}")
                        return
                    rate = int(resp.headers.get("X-Sample-Rate", SERVICE_SAMPLE_RATE))
                    async for raw in resp.content.iter_any():
                        data = carry + raw
                        usable = len(data) - (len(data) % 2)
                        carry = data[usable:]
                        if not usable:
                            continue
                        await self.stop_ttfb_metrics()
                        audio = await self._resampler.resample(
                            data[:usable], rate, self.sample_rate)
                        yield TTSAudioRawFrame(
                            audio=audio, sample_rate=self.sample_rate,
                            num_channels=1, context_id=context_id)
        except aiohttp.ClientError as exc:
            logger.warning(f"{self}: local speech service unreachable: {exc}")
            yield ErrorFrame(
                error=f"Local speech service unreachable at {self._base_url}: {exc}")
        finally:
            await self.stop_ttfb_metrics()
