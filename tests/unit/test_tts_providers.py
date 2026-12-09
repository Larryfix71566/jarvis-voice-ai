"""WS-44: the TTS provider factory (jarvis/bot/providers.py). Speech is
local only: two providers, a default voice, no credential, and the removed
cloud provider's old value refused by name. Also check_env's key list and
the launchd speech job. No Kokoro, no network."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from jarvis.bot import providers
from jarvis.bot.providers import (
    TTSConfigError,
    build_tts,
    check_tts_settings,
    initial_tts_voice,
    local_tts_url,
    local_tts_voice,
    normalize_tts_provider,
    tts_provider,
    tts_usage_labels,
)

REMOVED = "elevenlabs"  # the removed provider's old value; only its refusal is tested


def _settings(**kw):
    base = dict(jarvis_tts_provider="kokoro",
                jarvis_local_tts_voice=None, jarvis_local_tts_url=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _build(settings):
    return build_tts(settings, text_filters=["f"])


class TestProviderSelection:
    def test_default_is_kokoro(self):
        assert tts_provider({}) == "kokoro"
        assert tts_provider({"JARVIS_TTS_PROVIDER": ""}) == "kokoro"
        assert tts_provider({"JARVIS_TTS_PROVIDER": "  "}) == "kokoro"
        assert normalize_tts_provider(None) == "kokoro"

    def test_only_the_two_local_providers_exist(self):
        assert providers.TTS_PROVIDERS == ("kokoro", "designed")
        assert providers.TTS_LOCAL_PROVIDERS == providers.TTS_PROVIDERS

    def test_designed_accepted_case_insensitive(self):
        assert tts_provider({"JARVIS_TTS_PROVIDER": "Designed"}) == "designed"
        assert normalize_tts_provider(" DESIGNED ") == "designed"

    def test_kokoro_when_set_case_insensitive(self):
        assert tts_provider({"JARVIS_TTS_PROVIDER": "Kokoro"}) == "kokoro"

    def test_unknown_value_rejected(self):
        with pytest.raises(TTSConfigError):
            normalize_tts_provider("piper")

    @pytest.mark.parametrize("raw", [REMOVED, REMOVED.upper(), f" {REMOVED} "])
    def test_removed_provider_is_refused_by_name_with_the_valid_values(self, raw):
        with pytest.raises(TTSConfigError) as excinfo:
            normalize_tts_provider(raw)
        message = str(excinfo.value)
        assert "ElevenLabs was removed" in message
        assert "kokoro" in message and "designed" in message
        with pytest.raises(TTSConfigError, match="was removed"):
            tts_provider({"JARVIS_TTS_PROVIDER": raw})
        with pytest.raises(TTSConfigError, match="was removed"):
            check_tts_settings(_settings(jarvis_tts_provider=raw))

    def test_settings_without_the_field_mean_default(self):
        assert providers.settings_tts_provider(SimpleNamespace()) == "kokoro"


class TestDefaultVoice:
    def test_default_local_voice_is_the_recorded_preset(self):
        assert providers.DEFAULT_LOCAL_TTS_VOICE == "bm_daniel"

    def test_it_is_the_preset_the_speech_service_records(self):
        """The same literal as KOKORO_RECORDED in the speech service's
        design_voice.py (read as text: that service is not importable here)."""
        from pathlib import Path

        source = (Path(providers.__file__).resolve().parents[2]
                  / "services" / "mortimer-speech" / "design_voice.py").read_text(encoding="utf-8")
        recorded = next(line for line in source.splitlines()
                        if line.startswith("KOKORO_RECORDED = "))
        assert '"voice": "bm_daniel"' in recorded and '"date": "2026-11-30"' in recorded

    def test_settings_without_the_field_get_the_default_voice(self):
        assert local_tts_voice(SimpleNamespace()) == "bm_daniel"
        assert initial_tts_voice(SimpleNamespace()) == "bm_daniel"
        assert check_tts_settings(SimpleNamespace()) == "kokoro"

    def test_a_voice_that_is_set_but_empty_is_not_defaulted(self):
        assert local_tts_voice(_settings(jarvis_local_tts_voice="  ")) is None
        assert local_tts_voice(_settings(jarvis_local_tts_voice=None)) is None

    def test_no_other_default_voice_exists_in_source(self):
        assert "af_heart" not in open(providers.__file__, encoding="utf-8").read()


class TestBuild:
    def test_a_fresh_checkout_builds_the_kokoro_client(self):
        """No TTS settings at all: kokoro, bm_daniel, the default address."""
        pytest.importorskip("pipecat")
        pytest.importorskip("aiohttp")
        from jarvis.bot.local_tts import LocalSpeechTTSService

        tts = build_tts(SimpleNamespace(), text_filters=None)
        assert isinstance(tts, LocalSpeechTTSService)
        assert tts._voice == "bm_daniel"
        assert tts._base_url == "http://127.0.0.1:7863"
        assert tts._engine_label == "Kokoro"

    def test_build_takes_no_cloud_classes_and_no_voice_row(self):
        import inspect

        assert list(inspect.signature(build_tts).parameters) == ["settings", "text_filters"]

    def test_removed_provider_refuses_to_build(self):
        with pytest.raises(TTSConfigError, match="ElevenLabs was removed"):
            _build(_settings(jarvis_tts_provider=REMOVED))

    def test_kokoro_with_an_empty_voice_refuses_with_clear_message(self):
        with pytest.raises(TTSConfigError, match="JARVIS_LOCAL_TTS_VOICE"):
            _build(_settings(jarvis_tts_provider="kokoro"))
        with pytest.raises(TTSConfigError, match=r"set but empty.*default \(bm_daniel\)"):
            check_tts_settings(_settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="  "))

    def test_refusals_no_longer_point_at_the_removed_provider(self):
        for provider in ("kokoro", "designed"):
            with pytest.raises(TTSConfigError) as excinfo:
                check_tts_settings(_settings(jarvis_tts_provider=provider))
            message = str(excinfo.value)
            assert REMOVED not in message.lower()
            assert "no default" not in message.lower()

    def test_kokoro_builds_the_local_client(self):
        pytest.importorskip("pipecat")
        pytest.importorskip("aiohttp")
        from jarvis.bot.local_tts import LocalSpeechTTSService

        s = _settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_george")
        assert check_tts_settings(s) == "kokoro"
        tts = _build(s)
        assert isinstance(tts, LocalSpeechTTSService)
        assert tts._voice == "bm_george"
        assert tts._base_url == "http://127.0.0.1:7863"

    def test_designed_with_an_empty_voice_refuses_naming_the_fallback(self):
        with pytest.raises(TTSConfigError, match="Kokoro fallback voice"):
            check_tts_settings(_settings(jarvis_tts_provider="designed"))
        with pytest.raises(TTSConfigError, match="JARVIS_LOCAL_TTS_VOICE"):
            _build(_settings(jarvis_tts_provider="designed", jarvis_local_tts_voice=" "))

    def test_designed_builds_the_local_client_with_fallback(self):
        pytest.importorskip("pipecat")
        pytest.importorskip("aiohttp")
        from jarvis.bot.local_tts import LocalSpeechTTSService

        s = _settings(jarvis_tts_provider="designed", jarvis_local_tts_voice="bm_x")
        assert check_tts_settings(s) == "designed"
        tts = _build(s)
        assert isinstance(tts, LocalSpeechTTSService)
        assert tts._voice == "designed:jarvis"
        assert tts._fallback_voice == "bm_x"
        assert tts._engine_label == "Designed voice (Qwen3-TTS)"
        assert tts._base_url == "http://127.0.0.1:7863"

    def test_kokoro_client_falls_back_to_its_own_voice_and_keeps_its_label(self):
        """The fallback is JARVIS_LOCAL_TTS_VOICE under both providers, so a
        later switch to a designed voice has something to fall back to. With
        the primary equal to it there is no retry and no warm-up."""
        pytest.importorskip("pipecat")
        pytest.importorskip("aiohttp")
        s = _settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_x")
        tts = _build(s)
        assert tts._voice == tts._fallback_voice == "bm_x"
        assert tts._engine_label == "Kokoro"

    def test_the_url_setting_is_used(self):
        s = _settings(jarvis_local_tts_voice="bm_x", jarvis_local_tts_url="http://127.0.0.1:9999")
        assert local_tts_url(s) == "http://127.0.0.1:9999"
        assert local_tts_url(SimpleNamespace()) == "http://127.0.0.1:7863"


class TestVoiceHandling:
    def test_usage_labels_are_local_for_both_providers(self):
        assert tts_usage_labels(_settings()) == ("local", "kokoro-82m")
        assert tts_usage_labels(SimpleNamespace()) == ("local", "kokoro-82m")
        assert tts_usage_labels(_settings(jarvis_tts_provider="designed")) == (
            "local", "qwen3-tts-0.6b-base")

    def test_initial_voice_per_provider(self):
        d = _settings(jarvis_tts_provider="designed", jarvis_local_tts_voice="bm_lewis")
        assert initial_tts_voice(d) == "designed:jarvis"
        k = _settings(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="bm_lewis")
        assert initial_tts_voice(k) == "bm_lewis"

    def test_the_voice_fixed_helpers_are_gone(self):
        """set_voice works again (closure plan 10.4 row 10): nothing says the
        voice cannot be changed under a local provider."""
        assert not hasattr(providers, "tts_voice_changeable")
        assert not hasattr(providers, "KOKORO_VOICE_SWITCH_MESSAGE")


class TestCheckEnv:
    def test_no_tts_key_is_demanded(self):
        from scripts import check_env

        for env in ({}, {"JARVIS_TTS_PROVIDER": "kokoro"}, {"JARVIS_TTS_PROVIDER": "designed"}):
            got = check_env.required_vars(env)
            assert "DEEPGRAM_API_KEY" in got
            assert not [name for name in got if REMOVED.upper() in name]


class TestLaunchd:
    def test_speech_job_is_on_by_default(self, monkeypatch):
        """Speech is local, so the default set needs the speech service. It
        stays out of SERVICES (mortimer.sh's drift guard compares that)."""
        from scripts import launchd_gen

        monkeypatch.delenv("JARVIS_TTS_PROVIDER", raising=False)
        assert launchd_gen.speech_wanted() is True
        assert launchd_gen._selected(None) == (*launchd_gen.ALL_SERVICES, "speech")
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
        # A value the provider factory refuses selects nothing by itself.
        monkeypatch.setenv("JARVIS_TTS_PROVIDER", REMOVED)
        assert launchd_gen.speech_wanted() is False
        assert launchd_gen.speech_wanted(True) is True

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

    def test_no_tts_settings_means_kokoro_with_the_default_voice(self):
        s = self._make()
        assert s.jarvis_tts_provider == "kokoro"
        assert s.jarvis_local_tts_voice == "bm_daniel"
        assert check_tts_settings(s) == "kokoro"

    def test_there_is_no_tts_credential_field(self):
        from jarvis.config import Settings

        assert not [name for name in Settings.model_fields if REMOVED in name.lower()]

    def test_removed_provider_refuses_at_startup(self):
        with pytest.raises(Exception, match="ElevenLabs was removed"):
            self._make(jarvis_tts_provider=REMOVED)

    def test_an_empty_voice_refuses(self):
        with pytest.raises(Exception, match="JARVIS_LOCAL_TTS_VOICE"):
            self._make(jarvis_tts_provider="kokoro", jarvis_local_tts_voice="")
        with pytest.raises(Exception, match="JARVIS_LOCAL_TTS_VOICE"):
            self._make(jarvis_tts_provider="designed", jarvis_local_tts_voice=" ")

    def test_designed_and_kokoro_with_a_voice_load(self):
        assert self._make(jarvis_tts_provider="designed",
                          jarvis_local_tts_voice="bm_x").jarvis_local_tts_voice == "bm_x"
        assert self._make(jarvis_tts_provider="kokoro",
                          jarvis_local_tts_voice="bm_x").jarvis_tts_provider == "kokoro"

    def test_an_old_env_file_with_the_removed_key_still_loads(self, tmp_path, monkeypatch):
        """D7: a .env that still carries the removed cloud TTS key (and
        nothing about the provider) must not make Settings fail: extra
        names are ignored."""
        pytest.importorskip("pydantic_settings")
        from jarvis.config import Settings, load_settings

        key = f"{REMOVED.upper()}_API_KEY"
        for name in ("JARVIS_TTS_PROVIDER", "JARVIS_LOCAL_TTS_VOICE", key):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("JARVIS_VAULT_PATH", str(tmp_path / "no-such.vault"))
        env_file = tmp_path / ".env"
        env_file.write_text(f"DEEPGRAM_API_KEY=dg\n{key}=old-key\nTAVILY_API_KEY=t\n",
                            encoding="utf-8")
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
        s = Settings(_env_file=str(env_file))
        assert s.jarvis_tts_provider == "kokoro"
        assert s.jarvis_local_tts_voice == "bm_daniel"
        assert not hasattr(s, key.lower())
        assert Settings.model_config["extra"] == "ignore"
        # The same through the real loader, with the key in the environment too.
        monkeypatch.setenv(key, "old-key")
        assert load_settings(env_file=str(env_file)).jarvis_tts_provider == "kokoro"
