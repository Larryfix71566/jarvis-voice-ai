"""WS-44: hearing on this Mac with the speech recogniser built into macOS.

`JARVIS_STT_PROVIDER=apple` puts this service where the cloud recogniser
stands; the rest of the pipeline (wake word, speaker gate, interruptions,
privacy checks) is the same. Sound goes by pipe to a small helper
(services/mortimer-hearing/apple_speech.swift), run with network access denied.
Silero decides when someone is talking; only that sound, plus a short lead-in,
is recognised. There is no fallback to a cloud service: if the helper cannot
run, Mortimer says so and typing still works.

Recognised words are never logged here.
"""
from __future__ import annotations

import asyncio
import json
import struct
import time
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path

from loguru import logger
from pipecat.frames.frames import (
    CancelFrame, EndFrame, InterimTranscriptionFrame, TranscriptionFrame,
)
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import STTService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601

HELPER = (Path(__file__).resolve().parents[2]
          / "services/mortimer-hearing/bin/mortimer-apple-hearing")
SAMPLE_RATE = 16000
# Silero reports speech after about 0.2 s of it; keep what came just before.
LEAD_IN_BYTES = int(0.8 * SAMPLE_RATE) * 2
READY_TIMEOUT_S = 10.0
FINISH_TIMEOUT_S = 4.0
MAX_RESTARTS, RESTART_WINDOW_S = 3, 60.0
UNAVAILABLE_MESSAGE = (
    "I can't hear you right now. You can type to me, or disconnect and connect again.")
_SANDBOX = ("/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)")


class AppleSpeechSTTService(STTService):
    def __init__(self, *, terms: list[str] | None = None, helper: Path | str = HELPER,
                 command: list[str] | None = None, **kwargs):
        super().__init__(
            sample_rate=SAMPLE_RATE,
            settings=STTSettings(model="apple-speech", language=Language.EN), **kwargs)
        self._command = command or [
            *_SANDBOX, str(helper), "--terms", json.dumps(list(terms or []))]
        self._helper = None if command else Path(helper)
        self.ready = False
        self.reason = "Starting hearing"
        # Told when hearing starts or stops working, so the orb's ring follows.
        self.on_change: Callable[[], Awaitable[None]] | None = None
        # Speaks a fixed sentence when hearing is lost. No model is involved.
        self.on_lost: Callable[[str], Awaitable[None]] | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._watchdog: asyncio.Task | None = None
        self._lead_in: deque[bytes] = deque()
        self._lead_in_size = 0
        self._talking = self._closed = self._told = False
        self._asked = self._answered = 0
        self._restarts: deque[float] = deque()

    @property
    def supports_ttfs(self) -> bool:
        return False  # the final words arrive only once the turn is over

    def can_generate_metrics(self) -> bool:
        return True

    # --- lifetime -----------------------------------------------------------

    async def start(self, frame):
        await super().start(frame)
        await self._launch()
        await self._changed()

    async def stop(self, frame: EndFrame):
        await super().stop(frame)
        await self._close()

    async def cancel(self, frame: CancelFrame):
        await super().cancel(frame)
        await self._close()

    async def cleanup(self):
        await super().cleanup()
        await self._close()

    async def _launch(self) -> None:
        if self._closed:
            return
        self._asked = self._answered = 0
        try:
            if self._helper is not None and not self._helper.is_file():
                raise RuntimeError("the hearing helper is not built")
            self._process = await asyncio.create_subprocess_exec(
                *self._command, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                limit=1 << 20)
            async with asyncio.timeout(READY_TIMEOUT_S):
                first = json.loads(await self._process.stdout.readline() or b"{}")
            if first.get("ready") is not True:
                # A fixed code from the helper (not_installed, unsupported, ...).
                raise RuntimeError(f"the helper answered {str(first.get('error'))[:40]}")
        except Exception as exc:  # noqa: BLE001 - reported, never a silent cloud switch
            self.ready = False
            self.reason = "Hearing is not available on this Mac"
            logger.error(f"{self}: apple_hearing_unavailable {type(exc).__name__}: {exc}")
            await self._kill()
            return
        self.ready = True
        self.reason = "Hearing on this Mac"
        self._told = False
        self._reader = asyncio.create_task(self._read(self._process))
        logger.info(f"{self}: apple_hearing_ready")

    async def _close(self) -> None:
        self._closed = True
        self.ready = False
        for task in (self._watchdog, self._reader):
            if task and task is not asyncio.current_task():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self._watchdog = self._reader = None
        await self._kill()

    async def _kill(self) -> None:
        process, self._process = self._process, None
        if process and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        if process:
            await process.wait()

    async def _changed(self) -> None:
        if self.on_change is None:
            return
        try:
            await self.on_change()
        except Exception as exc:  # noqa: BLE001 - display only
            logger.warning(f"{self}: hearing state not shown: {type(exc).__name__}")

    async def _lost(self) -> None:
        """The helper died or stopped answering. Restart it a few times, then
        say plainly that hearing is gone."""
        self.ready = False
        if self._closed:
            return
        await self._kill()
        now = time.monotonic()
        while self._restarts and now - self._restarts[0] > RESTART_WINDOW_S:
            self._restarts.popleft()
        if len(self._restarts) < MAX_RESTARTS:
            self._restarts.append(now)
            logger.warning(f"{self}: apple_hearing_restart count={len(self._restarts)}")
            await self._launch()
        if self._closed:
            return
        if not self.ready:
            self.reason = "Hearing stopped"
            await self._changed()
            await self._tell()

    async def _tell(self) -> None:
        """Say once that hearing is gone, so nobody talks to a deaf Mortimer."""
        if self._told or self.on_lost is None:
            return
        self._told = True
        await self.on_lost(UNAVAILABLE_MESSAGE)

    # --- sound in -----------------------------------------------------------

    def _send(self, kind: bytes, value: int, body: bytes = b"") -> None:
        """Never blocks the pipeline: the helper keeps up at 10x real time."""
        if self.ready and self._process and not self._process.stdin.is_closing():
            self._process.stdin.write(kind + struct.pack(">I", value) + body)

    async def run_stt(self, audio: bytes):
        if self._talking:
            self._send(b"A", len(audio), audio)
        else:
            self._lead_in.append(audio)
            self._lead_in_size += len(audio)
            while self._lead_in_size - len(self._lead_in[0]) >= LEAD_IN_BYTES:
                self._lead_in_size -= len(self._lead_in.popleft())
        yield None

    async def _handle_vad_user_started_speaking(self, frame):
        await super()._handle_vad_user_started_speaking(frame)
        if not self.ready:
            await self._tell()
        self._talking = True
        lead_in = b"".join(self._lead_in)
        self._clear_lead_in()
        if lead_in:
            self._send(b"A", len(lead_in), lead_in)

    async def _handle_vad_user_stopped_speaking(self, frame):
        await super()._handle_vad_user_stopped_speaking(frame)
        if not self._talking:
            return
        self._talking = False
        if not self.ready:
            return
        self._asked += 1
        self._send(b"F", self._asked)
        if self._watchdog is None or self._watchdog.done():
            self._watchdog = asyncio.create_task(self._watch(self._asked))

    def _clear_lead_in(self) -> None:
        self._lead_in.clear()
        self._lead_in_size = 0

    async def _watch(self, asked: int) -> None:
        """A helper that is alive but silent would leave Mortimer deaf."""
        while True:
            await asyncio.sleep(FINISH_TIMEOUT_S)
            if self._answered < asked:
                logger.warning(f"{self}: apple_hearing_no_answer")
                if self._process and self._process.returncode is None:
                    self._process.kill()  # the reader sees the exit and restarts it
                return
            if self._answered == self._asked:
                return
            asked = self._asked

    # --- words out ----------------------------------------------------------

    async def _read(self, process) -> None:
        try:
            while line := await process.stdout.readline():
                message = json.loads(line)
                if "part" in message:
                    # Only while someone is talking: a late early word must not
                    # open a turn that no finished words will close.
                    if self._talking:
                        await self.push_frame(InterimTranscriptionFrame(
                            str(message["part"]), self._user_id, time_now_iso8601(), Language.EN))
                elif "done" in message:
                    self._answered = int(message["done"])
                    text = str(message.get("text") or "").strip()
                    if text:
                        await self.push_frame(TranscriptionFrame(
                            text, self._user_id, time_now_iso8601(), Language.EN, finalized=True))
                elif "error" in message:
                    logger.warning(f"{self}: apple_hearing_error {str(message['error'])[:40]}")
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - no text in the log
            logger.warning(f"{self}: apple_hearing_read_failed {type(exc).__name__}")
        if not self._closed and process is self._process:
            await self._lost()
