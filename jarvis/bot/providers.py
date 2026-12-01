"""Provider factory for the voice pipeline (WS-44 item E; design reference:
docs/plans/MORTIMER_LOCAL_VOICE_AND_MINI_PLAN.md L2, L5, L13).

This module is the ONLY place `JARVIS_TTS_PROVIDER` is interpreted.
`jarvis/config.py` carries the raw strings as `Settings` fields (so `.env`
loads) and defers every decision to the helpers here.

  elevenlabs (default)  the existing cloud voice; needs ELEVENLABS_API_KEY.
  kokoro                the local speech service on 127.0.0.1:7863
                        (services/mortimer-speech). Needs JARVIS_LOCAL_TTS_VOICE,
                        which has no default: the voice is chosen by
                        measurement, so an unset value refuses at startup.
  designed              the same local speech service, speaking a voice that was
                        designed locally from a written description (no
                        ElevenLabs audio). Kokoro's JARVIS_LOCAL_TTS_VOICE is
                        still required: it is the fallback while the designed
                        voice's model loads, or if it fails.

Top-level imports are stdlib only: config.py and check_env.py import this,
and neither may drag in pipecat.
"""
from __future__ import annotations

import os
from typing import Any, Mapping

TTS_ELEVENLABS = "elevenlabs"
TTS_KOKORO = "kokoro"
TTS_DESIGNED = "designed"
TTS_PROVIDERS = (TTS_ELEVENLABS, TTS_KOKORO, TTS_DESIGNED)
TTS_LOCAL_PROVIDERS = (TTS_KOKORO, TTS_DESIGNED)

DEFAULT_LOCAL_TTS_URL = "http://127.0.0.1:7863"
ELEVENLABS_MODEL = "eleven_flash_v2_5"
KOKORO_MODEL_LABEL = "kokoro-82m"
DESIGNED_VOICE_ID = "designed:jarvis"
DESIGNED_MODEL_LABEL = "qwen3-tts-0.6b-base"


class TTSConfigError(ValueError):
    """The TTS provider selection is unusable; the message says how to fix it."""


def normalize_tts_provider(raw: str | None) -> str:
    """Empty/unset means the default. Anything else must be a known value."""
    value = (raw or "").strip().lower() or TTS_ELEVENLABS
    if value not in TTS_PROVIDERS:
        raise TTSConfigError(
            f"JARVIS_TTS_PROVIDER={raw!r} is not one of {', '.join(TTS_PROVIDERS)}")
    return value


def is_local_tts(provider: str) -> bool:
    return provider in TTS_LOCAL_PROVIDERS


def tts_provider(environ: Mapping[str, str] | None = None) -> str:
    """Provider from an environment mapping (default os.environ)."""
    env = os.environ if environ is None else environ
    return normalize_tts_provider(env.get("JARVIS_TTS_PROVIDER"))


def settings_tts_provider(settings: Any) -> str:
    """Provider from a Settings-like object; absent attribute means default."""
    return normalize_tts_provider(getattr(settings, "jarvis_tts_provider", None))


def local_tts_voice(settings: Any) -> str | None:
    voice = getattr(settings, "jarvis_local_tts_voice", None)
    voice = (voice or "").strip()
    return voice or None


def required_tts_env_vars(provider: str) -> tuple[str, ...]:
    """Credentials the chosen TTS provider needs (kokoro needs none)."""
    return ("ELEVENLABS_API_KEY",) if provider == TTS_ELEVENLABS else ()


def check_tts_settings(settings: Any) -> str:
    """Raise TTSConfigError if the selection cannot run; return the provider."""
    provider = settings_tts_provider(settings)
    if provider == TTS_DESIGNED and local_tts_voice(settings) is None:
        raise TTSConfigError(
            "JARVIS_TTS_PROVIDER=designed needs JARVIS_LOCAL_TTS_VOICE as its "
            "Kokoro fallback voice (spoken while the designed voice loads or if "
            "it fails); a Kokoro voice id such as one listed by GET "
            "http://127.0.0.1:7863/voices. Set it, or unset JARVIS_TTS_PROVIDER "
            "to go back to ElevenLabs.")
    if provider == TTS_KOKORO and local_tts_voice(settings) is None:
        raise TTSConfigError(
            "JARVIS_TTS_PROVIDER=kokoro needs JARVIS_LOCAL_TTS_VOICE (a Kokoro "
            "voice id such as one listed by GET http://127.0.0.1:7863/voices). "
            "There is no default: the voice is chosen by listening. Set it, or "
            "unset JARVIS_TTS_PROVIDER to go back to ElevenLabs.")
    if provider == TTS_ELEVENLABS and not getattr(settings, "elevenlabs_api_key", None):
        raise TTSConfigError(
            "ELEVENLABS_API_KEY is required while JARVIS_TTS_PROVIDER is elevenlabs.")
    return provider


def tts_usage_labels(settings: Any) -> tuple[str, str]:
    """(provider, model) the usage ledger should record for TTS."""
    provider = settings_tts_provider(settings)
    if provider == TTS_DESIGNED:
        return "local", DESIGNED_MODEL_LABEL
    if provider == TTS_KOKORO:
        return "local", KOKORO_MODEL_LABEL
    return "elevenlabs", ELEVENLABS_MODEL


def tts_voice_changeable(settings: Any) -> bool:
    """False under a local provider: the voice is fixed by configuration."""
    return settings is None or not is_local_tts(settings_tts_provider(settings))


KOKORO_VOICE_SWITCH_MESSAGE = (
    "The voice can't be changed while local speech is on; it uses the one "
    "voice set for it.")


def tts_voice_id(voice_row: Mapping[str, Any], settings: Any) -> str | None:
    """Voice id for a voices.yaml row. Under kokoro the catalog does not
    apply (its rows carry ElevenLabs ids), so the fixed local voice is used
    for every row; callers must not push a voice change in that mode."""
    if settings is not None:
        provider = settings_tts_provider(settings)
        if provider == TTS_DESIGNED:
            return DESIGNED_VOICE_ID
        if provider == TTS_KOKORO:
            return local_tts_voice(settings)
    return voice_row["elevenlabs_voice_id"]


def build_tts(
    settings: Any,
    voice_row: Mapping[str, Any],
    *,
    elevenlabs_cls: Any,
    elevenlabs_settings_cls: Any,
    text_filters: list | None = None,
) -> Any:
    """Construct the TTS service. The ElevenLabs classes are passed in by the
    pipeline (which owns that import) so existing wiring tests that patch
    them on the pipeline module keep working."""
    provider = check_tts_settings(settings)
    if provider == TTS_KOKORO:
        from jarvis.bot.local_tts import LocalSpeechTTSService

        return LocalSpeechTTSService(
            base_url=getattr(settings, "jarvis_local_tts_url", None) or DEFAULT_LOCAL_TTS_URL,
            voice=local_tts_voice(settings),
            engine_label="Kokoro",
            text_filters=text_filters,
        )
    if provider == TTS_DESIGNED:
        from jarvis.bot.local_tts import LocalSpeechTTSService

        return LocalSpeechTTSService(
            base_url=getattr(settings, "jarvis_local_tts_url", None) or DEFAULT_LOCAL_TTS_URL,
            voice=DESIGNED_VOICE_ID,
            fallback_voice=local_tts_voice(settings),
            engine_label="Designed voice (Qwen3-TTS)",
            text_filters=text_filters,
        )
    return elevenlabs_cls(
        api_key=settings.elevenlabs_api_key,
        settings=elevenlabs_settings_cls(
            voice=voice_row["elevenlabs_voice_id"],
            model=ELEVENLABS_MODEL,
            stability=0.5,
            similarity_boost=0.75,
        ),
        text_filters=text_filters,
    )
