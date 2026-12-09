"""Provider factory for the voice pipeline (WS-44 item E; design reference:
docs/plans/MORTIMER_LOCAL_VOICE_AND_MINI_PLAN.md L2, L5, L13).

This module is the ONLY place `JARVIS_TTS_PROVIDER` is interpreted.
`jarvis/config.py` carries the raw strings as `Settings` fields (so `.env`
loads) and defers every decision to the helpers here.

Speech is local, with no cloud fallback (ROADMAP 5.1, 2026-12-06). Both
providers speak through the local speech service on 127.0.0.1:7863
(services/mortimer-speech) and need no credential.

  kokoro (default)      a Kokoro preset voice, named by JARVIS_LOCAL_TTS_VOICE
                        (default bm_daniel). Unset or empty
                        JARVIS_TTS_PROVIDER means this.
  designed              a voice that was designed locally from a written
                        description. JARVIS_LOCAL_TTS_VOICE is its fallback:
                        spoken while the designed voice's model loads, or if
                        it fails.

The cloud provider that used to be the default was removed in 2026-12
(closure plan 10.4 row 11). Its old value is refused at startup with a
message that names the two values above.

Top-level imports are stdlib only: config.py and check_env.py import this,
and neither may drag in pipecat.
"""
from __future__ import annotations

import os
from typing import Any, Mapping

TTS_KOKORO = "kokoro"
TTS_DESIGNED = "designed"
TTS_PROVIDERS = (TTS_KOKORO, TTS_DESIGNED)
TTS_LOCAL_PROVIDERS = TTS_PROVIDERS
DEFAULT_TTS_PROVIDER = TTS_KOKORO
# Old values kept only so an old .env gets a clear refusal: value -> its name.
TTS_REMOVED_PROVIDERS = {"elevenlabs": "ElevenLabs"}

DEFAULT_LOCAL_TTS_URL = "http://127.0.0.1:7863"
# The Kokoro preset recorded as the owner's pick on 2026-11-30
# (KOKORO_RECORDED in services/mortimer-speech/design_voice.py).
DEFAULT_LOCAL_TTS_VOICE = "bm_daniel"
KOKORO_MODEL_LABEL = "kokoro-82m"
DESIGNED_VOICE_PREFIX = "designed:"
DESIGNED_VOICE_ID = "designed:jarvis"
DESIGNED_MODEL_LABEL = "qwen3-tts-0.6b-base"

_UNSET = object()


class TTSConfigError(ValueError):
    """The TTS provider selection is unusable; the message says how to fix it."""


def _valid_values() -> str:
    return " or ".join(TTS_PROVIDERS)


def normalize_tts_provider(raw: str | None) -> str:
    """Empty/unset means the default. Anything else must be a known value."""
    value = (raw or "").strip().lower() or DEFAULT_TTS_PROVIDER
    if value in TTS_REMOVED_PROVIDERS:
        raise TTSConfigError(
            f"JARVIS_TTS_PROVIDER={raw!r}: {TTS_REMOVED_PROVIDERS[value]} was "
            f"removed; speech is local only. Set JARVIS_TTS_PROVIDER to "
            f"{_valid_values()}, or unset it for {DEFAULT_TTS_PROVIDER}.")
    if value not in TTS_PROVIDERS:
        raise TTSConfigError(
            f"JARVIS_TTS_PROVIDER={raw!r} is not one of {', '.join(TTS_PROVIDERS)}")
    return value


def is_local_tts(provider: str) -> bool:
    """True for every provider that exists: speech is local only."""
    return provider in TTS_LOCAL_PROVIDERS


def tts_provider(environ: Mapping[str, str] | None = None) -> str:
    """Provider from an environment mapping (default os.environ)."""
    env = os.environ if environ is None else environ
    return normalize_tts_provider(env.get("JARVIS_TTS_PROVIDER"))


def settings_tts_provider(settings: Any) -> str:
    """Provider from a Settings-like object; absent attribute means default."""
    return normalize_tts_provider(getattr(settings, "jarvis_tts_provider", None))


def local_tts_voice(settings: Any) -> str | None:
    """JARVIS_LOCAL_TTS_VOICE from a Settings-like object. An absent attribute
    means the default; a value that is present but empty is None, which
    check_tts_settings refuses."""
    voice = getattr(settings, "jarvis_local_tts_voice", _UNSET)
    if voice is _UNSET:
        return DEFAULT_LOCAL_TTS_VOICE
    voice = (voice or "").strip()
    return voice or None


def local_tts_url(settings: Any) -> str:
    """Base URL of the local speech service."""
    return getattr(settings, "jarvis_local_tts_url", None) or DEFAULT_LOCAL_TTS_URL


def check_tts_settings(settings: Any) -> str:
    """Raise TTSConfigError if the selection cannot run; return the provider."""
    provider = settings_tts_provider(settings)
    if provider == TTS_DESIGNED and local_tts_voice(settings) is None:
        raise TTSConfigError(
            "JARVIS_TTS_PROVIDER=designed needs JARVIS_LOCAL_TTS_VOICE as its "
            "Kokoro fallback voice (spoken while the designed voice loads or if "
            "it fails), and it is set but empty. Set it to a Kokoro voice id "
            "such as one listed by GET http://127.0.0.1:7863/voices, or remove "
            f"the line to use the default ({DEFAULT_LOCAL_TTS_VOICE}).")
    if provider == TTS_KOKORO and local_tts_voice(settings) is None:
        raise TTSConfigError(
            "JARVIS_TTS_PROVIDER=kokoro needs JARVIS_LOCAL_TTS_VOICE, and it "
            "is set but empty. Set it to a Kokoro voice id such as one listed "
            "by GET http://127.0.0.1:7863/voices, or remove the line to use "
            f"the default ({DEFAULT_LOCAL_TTS_VOICE}).")
    return provider


def tts_usage_labels(settings: Any) -> tuple[str, str]:
    """(provider, model) the usage ledger should record for TTS."""
    provider = settings_tts_provider(settings)
    if provider == TTS_DESIGNED:
        return "local", DESIGNED_MODEL_LABEL
    return "local", KOKORO_MODEL_LABEL


def initial_tts_voice(settings: Any) -> str | None:
    """The local voice a session starts with. config/voices.yaml is the menu
    for switching afterwards, not a second source of this."""
    if settings_tts_provider(settings) == TTS_DESIGNED:
        return DESIGNED_VOICE_ID
    return local_tts_voice(settings)


def build_tts(settings: Any, *, text_filters: list | None = None) -> Any:
    """Construct the TTS service: the client of the local speech service.
    The fallback voice is JARVIS_LOCAL_TTS_VOICE under both providers, so a
    later switch to a designed voice (jarvis/bot/voice_switch.py) still has
    a voice to speak with while that voice's model loads."""
    provider = check_tts_settings(settings)
    from jarvis.bot.local_tts import LocalSpeechTTSService

    fallback = local_tts_voice(settings)
    if provider == TTS_DESIGNED:
        return LocalSpeechTTSService(
            base_url=local_tts_url(settings),
            voice=DESIGNED_VOICE_ID,
            fallback_voice=fallback,
            engine_label="Designed voice (Qwen3-TTS)",
            text_filters=text_filters,
        )
    return LocalSpeechTTSService(
        base_url=local_tts_url(settings),
        voice=fallback,
        fallback_voice=fallback,
        engine_label="Kokoro",
        text_filters=text_filters,
    )
