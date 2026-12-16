"""set_voice tool + app-message voice path (plan Phase 5, steps 5.3-5.4;
closure plan 10.4 row 10).

config/voices.yaml is the menu: each entry maps a catalog id to a voice of
the local speech service (`local_voice`). `VoiceSwitcher.switch` is the one
switch path; the Supervisor's set_voice tool and the app's `voice/set`
message both call it. It runs one switch at a time, in the order the calls
arrived, whichever caller they came from, so the later of two switches is
the one left in effect. Before anything changes it asks the speech service
what it offers, and refuses with a fixed sentence (no model in the path)
when the service does not answer, does not offer the voice, or reports a
designed voice as failed. A switch lasts for the session and is not saved.

Resolution is pure and testable; the side effect (pushing a
TTSUpdateSettingsFrame into the pipeline) and the HTTP lookup are injected
so the CLI and the tests can reuse resolution without a pipeline.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

import yaml

from jarvis.bot.providers import DEFAULT_LOCAL_TTS_URL, DESIGNED_VOICE_PREFIX
from jarvis.prompts import render_voice_catalog

_logger = logging.getLogger(__name__)

VOICES_PATH = Path(__file__).resolve().parents[2] / "config" / "voices.yaml"

# How long the switch waits for the local speech service to say what it offers.
SERVICE_TIMEOUT_S = 2.0

# The three refusals. Fixed sentences: nothing is interpolated and no model
# writes them.
VOICE_SERVICE_UNREACHABLE_MESSAGE = (
    "I can't change the voice right now because the local speech service "
    "isn't answering.")
VOICE_NOT_OFFERED_MESSAGE = (
    "I can't switch to that voice because the local speech service doesn't "
    "offer it.")
VOICE_UNUSABLE_MESSAGE = (
    "I can't switch to that voice because the local speech service reports "
    "that it failed to load.")

SET_VOICE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "set_voice",
        "description": (
            "Switch the speaking voice. Call when the user asks to change "
            "or select a voice."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "voice": {
                    "type": "string",
                    "description": "Voice id or label from the catalog",
                },
            },
            "required": ["voice"],
        },
    },
}


def load_voice_catalog(path: str | Path | None = None) -> dict:
    data = yaml.safe_load(Path(path or VOICES_PATH).read_text(encoding="utf-8"))
    return {"default": data["default"], "voices": data["voices"]}


def resolve_voice(query: str, catalog: dict) -> dict | None:
    """id exact, else case-insensitive label substring. None if no match."""
    q = query.strip().lower()
    if not q:
        return None
    for v in catalog["voices"]:
        if v["id"].lower() == q:
            return v
    for v in catalog["voices"]:
        if q in v["label"].lower():
            return v
    return None


def available_list(catalog: dict) -> str:
    return ", ".join(v["id"] for v in catalog["voices"])


def catalog_summary(catalog: dict) -> str:
    return render_voice_catalog(catalog["voices"])


def catalog_id_for_voice(catalog: dict, local_voice: str | None) -> str | None:
    """The catalog id whose `local_voice` is this local voice id, if any."""
    if not local_voice:
        return None
    for v in catalog["voices"]:
        if v.get("local_voice") == local_voice:
            return v["id"]
    return None


@dataclass(frozen=True)
class ServiceVoices:
    """What the local speech service said it offers.

    `voices` is GET /voices' flat list of ids; designed voices are in it as
    "designed:<name>". Their load states are not in that answer: they are in
    GET /health's `designed` map (cold, loading, ready, or "failed: ...").
    `designed` is None when /health did not answer."""

    voices: tuple[str, ...]
    designed: dict[str, str] | None = None


async def fetch_service_voices(
    base_url: str, timeout_s: float = SERVICE_TIMEOUT_S, *, designed: bool = True,
) -> ServiceVoices | None:
    """Ask the local speech service what it offers. None when GET /voices
    does not give a usable answer within `timeout_s`. Never raises.

    `designed` says whether the caller needs the designed-voice load states:
    only then is GET /health asked as well (another `timeout_s` at most).
    Without it the answer's `designed` is None and one request is made."""
    import aiohttp

    base = base_url.rstrip("/")
    timeout = aiohttp.ClientTimeout(total=timeout_s)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(f"{base}/voices") as resp:
                if resp.status != 200:
                    return None
                body = await resp.json(content_type=None)
            listed = body.get("voices") if isinstance(body, dict) else None
            if not isinstance(listed, list):
                return None
            voices = tuple(v for v in listed if isinstance(v, str))
            if not designed:
                return ServiceVoices(voices=voices, designed=None)
            states: dict[str, str] | None = None
            try:
                async with session.get(f"{base}/health") as resp:
                    if resp.status == 200:
                        health = await resp.json(content_type=None)
                        raw = health.get("designed") if isinstance(health, dict) else None
                        states = ({str(k): str(v) for k, v in raw.items()}
                                  if isinstance(raw, dict) else {})
            except Exception:  # noqa: BLE001 - reported as "states unknown"
                states = None
            return ServiceVoices(voices=voices, designed=states)
    except Exception as exc:  # noqa: BLE001 - unreachable is an answer, not an error
        _logger.info("voice_switch service_unreachable error_type=%s",
                     type(exc).__name__[:64])
        return None


@dataclass(frozen=True)
class SwitchResult:
    ok: bool
    message: str          # the sentence for the user, either way
    reason: str           # switched | unknown_voice | unreachable | not_offered | unusable
    voice: dict | None = None


class VoiceSwitcher:
    """The one voice-switch path for a session.

    `push_frame` receives a TTSUpdateSettingsFrame carrying the new local
    voice; the TTS service applies it between sentences. `active_voice` is
    the local voice the session's TTS service was built with. `fetch` is
    `fetch_service_voices` unless a test injects another; it is called as
    `fetch(base_url, designed=<the target is a designed voice>)`.

    `switch` is serialised here, per switcher, so every caller (the tool, the
    app message) takes the same turn in the same queue."""

    def __init__(
        self,
        catalog: dict,
        *,
        push_frame: Callable[[Any], Awaitable[None]],
        active_voice: str | None,
        base_url: str | None = None,
        fetch: Callable[..., Awaitable[ServiceVoices | None]] | None = None,
    ) -> None:
        self._catalog = catalog
        self._push_frame = push_frame
        self._active_voice = active_voice
        self._base_url = base_url or DEFAULT_LOCAL_TTS_URL
        self._fetch = fetch
        # Made on first use, on the loop that runs the session.
        self._lock: asyncio.Lock | None = None
        # Strong references to the shielded apply step (see `_decide`).
        self._applying: set[asyncio.Future] = set()

    @property
    def active_voice(self) -> str | None:
        """The local voice id in use."""
        return self._active_voice

    @property
    def current(self) -> str:
        """What the app is told: the catalog id whose local_voice is the
        active voice, else the raw local voice id."""
        return (catalog_id_for_voice(self._catalog, self._active_voice)
                or self._active_voice or "")

    async def switch(self, query: str) -> SwitchResult:
        """Switch to a catalog voice, or refuse and change nothing.

        One switch at a time, first come first served (asyncio.Lock wakes
        waiters in arrival order), so of two overlapping calls the later
        one is applied last and wins, even when the earlier one is slower."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            result = await self._decide(query)
        _logger.info("voice_switch result=%s voice=%s", result.reason,
                     result.voice["id"] if result.voice else "-")
        return result

    async def _decide(self, query: str) -> SwitchResult:
        voice = resolve_voice(query, self._catalog)
        if voice is None:
            return SwitchResult(
                False,
                f"I don't have a voice called '{query}'. "
                f"Available: {available_list(self._catalog)}.",
                "unknown_voice")
        local_voice = voice.get("local_voice")
        # Looked up at call time so a test can replace the module function.
        fetch = self._fetch or fetch_service_voices
        is_designed = (isinstance(local_voice, str)
                       and local_voice.startswith(DESIGNED_VOICE_PREFIX))
        # A Kokoro preset needs GET /voices only; the load states (GET
        # /health) are asked for a designed voice alone.
        offered = await fetch(self._base_url, designed=is_designed)
        if offered is None:
            return SwitchResult(False, VOICE_SERVICE_UNREACHABLE_MESSAGE, "unreachable", voice)
        if not isinstance(local_voice, str) or local_voice not in offered.voices:
            return SwitchResult(False, VOICE_NOT_OFFERED_MESSAGE, "not_offered", voice)
        if is_designed:
            if offered.designed is None:
                # The states could not be read, so "usable" is not established.
                return SwitchResult(
                    False, VOICE_SERVICE_UNREACHABLE_MESSAGE, "unreachable", voice)
            if offered.designed.get(local_voice, "").startswith("failed"):
                return SwitchResult(False, VOICE_UNUSABLE_MESSAGE, "unusable", voice)
        from pipecat.frames.frames import TTSUpdateSettingsFrame
        from pipecat.services.settings import TTSSettings

        frame = TTSUpdateSettingsFrame(delta=TTSSettings(voice=local_voice))
        # Pushing the frame and recording the voice are one step that a
        # cancellation cannot split: a caller cancelled while the frame is
        # on its way (session teardown, a tool call the user spoke over)
        # must not leave the pipeline on the new voice and this object on
        # the old one. The step runs shielded; a cancelled caller waits for
        # it, still holding the lock, and then passes the cancellation on.
        apply = asyncio.ensure_future(self._apply(frame, local_voice))
        self._applying.add(apply)
        apply.add_done_callback(self._applying.discard)
        try:
            await asyncio.shield(apply)
        except asyncio.CancelledError:
            # A second cancellation can interrupt the wait itself. Keep the
            # lock until the submitted frame and the voice state agree.
            while not apply.done():
                try:
                    await asyncio.wait([apply])
                except asyncio.CancelledError:
                    continue
            # Once the caller is cancelled nothing else awaits the step, so
            # its outcome is read here; otherwise a failed push would be
            # reported later as "Task exception was never retrieved", with
            # its text. Only the error type is logged.
            if not apply.cancelled() and apply.exception() is not None:
                _logger.warning("voice_switch_apply_failed error_type=%s",
                                type(apply.exception()).__name__)
            raise
        return SwitchResult(True, f"Voice switched to {voice['label']}.", "switched", voice)

    async def _apply(self, frame: Any, local_voice: str) -> None:
        await self._push_frame(frame)
        self._active_voice = local_voice


def build_set_voice_tool(
    switcher: VoiceSwitcher,
    *,
    announce: Callable[[], Awaitable[None]] | None = None,
) -> tuple[dict, Callable[[dict], Any]]:
    """Return (openai_tool_schema, async_handler) for set_voice.

    The handler returns the confirmation sentence, which the Supervisor then
    speaks in the new voice, or one of the refusals above.

    `announce` tells the app which voice is now current (the pipeline passes
    its one `voice/current` sender). It is called after a switch that
    happened, so the app's picker follows a voice changed by speech; a
    refusal changed nothing and announces nothing. A failed announcement is
    logged and does not change the tool's answer.
    """

    async def handler(arguments: dict) -> str:
        result = await switcher.switch(str(arguments.get("voice", "")))
        if result.ok and announce is not None:
            try:
                await announce()
            except Exception as exc:  # noqa: BLE001 - the switch itself stands
                _logger.warning("voice_current_send_failed error_type=%s",
                                type(exc).__name__[:64])
        return result.message

    return SET_VOICE_SCHEMA, handler
