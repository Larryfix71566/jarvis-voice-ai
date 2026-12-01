"""WS-44 item E: the TTS provider factory (jarvis/bot/providers.py), the
set_voice no-op under kokoro, check_env's key requirement and the optional
launchd job. No Kokoro, no network."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from jarvis.bot import providers
from jarvis.bot.providers import (
    TTSConfigError,
    build_tts,
    check_tts_settings,
    normalize_tts_provider,
    tts_provider,
    tts_usage_labels,
    tts_voice_changeable,
    tts_voice_id,
)

ROW = {"id": "jarvis", "label": "Jarvis", "elevenlabs_voice_id": "EL_ID"}


def _settings(**kw):
    base = dict(elevenlabs_api_key="el-key", jarvis_tts_provider="elevenlabs",
                jarvis_local_tts_voice=None, jarvis_local_tts_url=None)
    base.update(kw)
    return SimpleNamespace(**base)


class _FakeEL:
    class Settings:
        def __init__(self, **kw):
            self.kw = kw

    def __init__(self, **kw):
        self.kw = kw


def _build(settings):
    return build_tts(settings, ROW, elevenlabs_cls=_FakeEL,
                     elevenlabs_settings_cls=_FakeEL.Settings, text_filters=["f"])


class TestProviderSelection:
    def test_default_is_elevenlabs(self):
        assert tts_provider({}) == "elevenlabs"
        assert tts_provider({"JARVIS_TTS_PROVIDER": ""}) == "elevenlabs"
        assert tts_provider({"JARVIS_TTS_PROVIDER": "  "}) == "elevenlabs"

    def test_designed_accepted_case_insensitive(self):
        assert tts_provider({"JARVIS_TTS_PROVIDER": "Designed"}) == "designed"
        assert normalize_tts_provider(" DESIGNED ") == "designed"

    def test_kokoro_when_set_case_insensitive(self):
        assert tts_provider({"JARVIS_TTS_PROVIDER": "Kokoro"}) == "kokoro"

    def test_unknown_value_rejected(self):
        with pytest.raises(TTSConfigError):
            normalize_tts_provider("piper")

    def test_settings_without_the_field_mean_default(self):
        assert providers.settings_tts_provider(SimpleNamespace()) == "elevenlabs"


class TestBuild:
    def test_elevenlabs_default_builds_the_cloud_service(self):
        tts = _build(_settings())
        assert isinstance(tts, _FakeEL)
        assert tts.kw["api_key"] == "el-key"
        assert tts.kw["settings"].kw["voice"] == "EL_ID"
        assert tts.kw["settings"].kw["model"] == "eleven_flash_v2_5"
        assert tts.kw["text_filters"] == ["f"]

    def test_elevenlabs_without_key_refuses(self):
        with pytest.raises(TTSConfigError, match="ELEVENLABS_API_KEY"):
            _build(_settings(elevenlabs_api_key=None))

    def test_kokoro_without_voice_refuses_with_clear_message(self):
        with pytest.raises(TTSConfigError, match="JARVIS_LOCAL_TTS_VOICE"):
            _build(_settings(jarvis_tts_provider="kokoro"))
        with pytest.raises(TTSConfigError, match="no default|There is no default"):
            check_tts_settings(_settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="  "))

    def test_kokoro_needs_no_elevenlabs_key(self):
        s = _settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_george",
                      elevenlabs_api_key=None)
        assert check_tts_settings(s) == "kokoro"

    def test_kokoro_builds_the_local_client(self):
        pytest.importorskip("pipecat")
        pytest.importorskip("aiohttp")
        from jarvis.bot.local_tts import LocalSpeechTTSService

        s = _settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_george",
                      elevenlabs_api_key=None)
        tts = _build(s)
        assert isinstance(tts, LocalSpeechTTSService)
        assert tts._voice == "bm_george"
        assert tts._base_url == "http://127.0.0.1:7863"

    def test_designed_without_local_voice_refuses_naming_the_fallback(self):
        with pytest.raises(TTSConfigError, match="Kokoro fallback voice"):
            check_tts_settings(_settings(jarvis_tts_provider="designed"))
        with pytest.raises(TTSConfigError, match="JARVIS_LOCAL_TTS_VOICE"):
            _build(_settings(jarvis_tts_provider="designed", jarvis_local_tts_voice=" "))

    def test_designed_needs_no_elevenlabs_key(self):
        s = _settings(jarvis_tts_provider="designed", jarvis_local_tts_voice="bm_x",
                      elevenlabs_api_key=None)
        assert check_tts_settings(s) == "designed"

    def test_designed_builds_the_local_client_with_fallback(self):
        pytest.importorskip("pipecat")
        pytest.importorskip("aiohttp")
        from jarvis.bot.local_tts import LocalSpeechTTSService

        s = _settings(jarvis_tts_provider="designed", jarvis_local_tts_voice="bm_x",
                      elevenlabs_api_key=None)
        tts = _build(s)
        assert isinstance(tts, LocalSpeechTTSService)
        assert tts._voice == "designed:jarvis"
        assert tts._fallback_voice == "bm_x"
        assert tts._engine_label == "Designed voice (Qwen3-TTS)"
        assert tts._base_url == "http://127.0.0.1:7863"

    def test_kokoro_client_has_no_fallback_and_keeps_its_label(self):
        pytest.importorskip("pipecat")
        pytest.importorskip("aiohttp")
        s = _settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_x",
                      elevenlabs_api_key=None)
        tts = _build(s)
        assert tts._fallback_voice is None and tts._engine_label == "Kokoro"

    def test_no_default_voice_exists_in_source(self):
        assert "af_heart" not in open(providers.__file__, encoding="utf-8").read()


class TestVoiceHandling:
    def test_usage_labels(self):
        assert tts_usage_labels(_settings()) == ("elevenlabs", "eleven_flash_v2_5")
        assert tts_usage_labels(_settings(jarvis_tts_provider="kokoro"))[0] == "local"

    def test_designed_usage_labels(self):
        assert tts_usage_labels(_settings(jarvis_tts_provider="designed")) == (
            "local", "qwen3-tts-0.6b-base")

    def test_designed_voice_id_and_not_changeable(self):
        d = _settings(jarvis_tts_provider="designed", jarvis_local_tts_voice="bm_lewis")
        assert tts_voice_id(ROW, d) == "designed:jarvis"
        assert not tts_voice_changeable(d)

    def test_voice_id_per_provider(self):
        assert tts_voice_id(ROW, _settings()) == "EL_ID"
        assert tts_voice_id(ROW, None) == "EL_ID"
        k = _settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_lewis")
        assert tts_voice_id(ROW, k) == "bm_lewis"

    def test_changeable(self):
        assert tts_voice_changeable(None)
        assert tts_voice_changeable(_settings())
        assert not tts_voice_changeable(_settings(jarvis_tts_provider="kokoro"))

    async def test_set_voice_is_a_noop_under_kokoro_and_says_so(self):
        pytest.importorskip("pipecat")
        from jarvis.bot.voice_switch import build_set_voice_tool

        pushed = []

        async def push(frame):
            pushed.append(frame)

        catalog = {"default": "jarvis", "voices": [ROW]}
        k = _settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_lewis")
        _, handler = build_set_voice_tool(push, catalog, k)
        reply = await handler({"voice": "jarvis"})
        assert pushed == []
        assert "can't be changed" in reply

    async def test_set_voice_still_switches_under_elevenlabs(self):
        pytest.importorskip("pipecat")
        from jarvis.bot.voice_switch import build_set_voice_tool

        pushed = []

        async def push(frame):
            pushed.append(frame)

        catalog = {"default": "jarvis", "voices": [ROW]}
        _, handler = build_set_voice_tool(push, catalog, _settings())
        assert "switched" in await handler({"voice": "jarvis"})
        assert len(pushed) == 1


class TestCheckEnv:
    def test_elevenlabs_key_demanded_by_default(self):
        from scripts import check_env

        assert "ELEVENLABS_API_KEY" in check_env.required_vars({})
        assert "DEEPGRAM_API_KEY" in check_env.required_vars({})

    def test_elevenlabs_key_not_demanded_under_kokoro(self):
        from scripts import check_env

        got = check_env.required_vars({"JARVIS_TTS_PROVIDER": "kokoro"})
        assert "ELEVENLABS_API_KEY" not in got
        assert "DEEPGRAM_API_KEY" in got


class TestLaunchd:
    def test_speech_job_is_off_by_default(self, monkeypatch):
        from scripts import launchd_gen

        monkeypatch.delenv("JARVIS_TTS_PROVIDER", raising=False)
        assert launchd_gen._selected(None) == launchd_gen.ALL_SERVICES
        assert "speech" not in launchd_gen.SERVICES

    def test_speech_job_on_by_flag_or_provider(self, monkeypatch):
        from scripts import launchd_gen

        monkeypatch.delenv("JARVIS_TTS_PROVIDER", raising=False)
        assert "speech" in launchd_gen._selected(None, speech=True)
        monkeypatch.setenv("JARVIS_TTS_PROVIDER", "kokoro")
        assert "speech" in launchd_gen._selected(None)
        monkeypatch.setenv("JARVIS_TTS_PROVIDER", "designed")
        assert launchd_gen.speech_wanted() is True
        assert "speech" in launchd_gen._selected(None)
        monkeypatch.setenv("JARVIS_TTS_PROVIDER", "elevenlabs")
        assert launchd_gen.speech_wanted() is False

    def test_speech_plist_is_a_keepalive_daemon_with_the_reserved_label(self):
        import plistlib
        from pathlib import Path

        from scripts import launchd_gen

        parsed = plistlib.loads(launchd_gen.render("speech", Path("/repo")).encode())
        assert parsed["Label"] == "com.mortimer.speech"
        assert parsed["ProgramArguments"] == [
            "/bin/bash", "-c", "cd /repo && exec ./services/mortimer-speech/run.sh"]
        assert parsed["KeepAlive"] is True
        assert launchd_gen._selected("speech") == ("speech",)


class TestSettingsValidation:
    """jarvis.config.Settings defers to providers.check_tts_settings."""

    def _make(self, **kw):
        pytest.importorskip("pydantic_settings")
        from jarvis.config import Settings

        return Settings(_env_file=None, deepgram_api_key="dg", **kw)

    def test_default_needs_the_elevenlabs_key(self):
        with pytest.raises(Exception, match="ELEVENLABS_API_KEY"):
            self._make()
        assert self._make(elevenlabs_api_key="k").jarvis_tts_provider == "elevenlabs"

    def test_kokoro_without_voice_refuses(self):
        with pytest.raises(Exception, match="JARVIS_LOCAL_TTS_VOICE"):
            self._make(jarvis_tts_provider="kokoro")

    def test_designed_without_voice_refuses_and_with_voice_needs_no_key(self):
        with pytest.raises(Exception, match="JARVIS_LOCAL_TTS_VOICE"):
            self._make(jarvis_tts_provider="designed")
        s = self._make(jarvis_tts_provider="designed", jarvis_local_tts_voice="bm_x")
        assert s.elevenlabs_api_key is None

    def test_kokoro_with_voice_needs_no_elevenlabs_key(self):
        s = self._make(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_x")
        assert s.elevenlabs_api_key is None
