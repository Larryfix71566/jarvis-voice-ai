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
WARM_TIMEOUT_S = 2.0


class LocalSpeechTTSService(TTSService):
    def __init__(self, *, base_url: str, voice: str, speed: float | None = None,
                 fallback_voice: str | None = None, engine_label: str = "Kokoro",
                 **kwargs):
        super().__init__(push_start_frame=True, push_stop_frames=True, **kwargs)
        self._base_url = base_url.rstrip("/")
        self._voice = voice
        self._speed = speed
        self._fallback_voice = fallback_voice
        self._engine_label = engine_label
        self._resampler = create_stream_resampler()

    def can_generate_metrics(self) -> bool:
        return True

    async def start(self, frame):
        await super().start(frame)
        if not self._fallback_voice:
            return
        # Designed mode: ask the service to start loading the voice's model.
        # Never raises and never waits long; the fallback voice covers a slow load.
        try:
            timeout = aiohttp.ClientTimeout(total=WARM_TIMEOUT_S)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                        f"{self._base_url}/warm", json={"voice": self._voice}) as resp:
                    if resp.status != 200:
                        logger.warning(f"{self}: /warm returned {resp.status}")
        except Exception as exc:  # noqa: BLE001 - warm-up is best effort
            logger.warning(f"{self}: voice warm-up failed: {exc}")

    async def _stream(self, session, text: str, voice: str, context_id: str,
                      failure: list):
        """Yield audio frames for one voice. On a non-200 before any audio,
        append the failure text to `failure` and yield nothing."""
        payload: dict = {"text": text, "voice": voice}
        if self._speed is not None:
            payload["speed"] = self._speed
        carry = b""  # a chunk may split a 16-bit sample; keep the odd byte
        async with session.post(f"{self._base_url}/synthesize", json=payload) as resp:
            if resp.status != 200:
                detail = (await resp.text())[:200]
                failure.append(f"{resp.status}: {detail}")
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

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=CONNECT_TIMEOUT_S)
        try:
            await self.start_tts_usage_metrics(text)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                failure: list = []
                async for frame in self._stream(
                        session, text, self._voice, context_id, failure):
                    yield frame
                if not failure:
                    return
                fb = self._fallback_voice
                if not fb or fb == self._voice:
                    yield ErrorFrame(
                        error=f"Local speech service returned {failure[0]}")
                    return
                logger.warning(
                    f"{self}: voice {self._voice!r} failed ({failure[0]}); "
                    f"retrying with fallback voice {fb!r}")
                second: list = []
                async for frame in self._stream(session, text, fb, context_id, second):
                    yield frame
                if second:
                    yield ErrorFrame(
                        error=(f"Local speech service failed for voice "
                               f"{self._voice!r} ({failure[0]}) and fallback "
                               f"{fb!r} ({second[0]})"))
        except aiohttp.ClientError as exc:
            logger.warning(f"{self}: local speech service unreachable: {exc}")
            yield ErrorFrame(
                error=f"Local speech service unreachable at {self._base_url}: {exc}")
        finally:
            await self.stop_ttfb_metrics()
