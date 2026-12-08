"""Unit tests for jarvis/config.py (plan Phase 0 Tests)."""

import logging
import os

import pytest

from jarvis.config import expand_env_vars, load_settings

REQUIRED = ("DEEPGRAM_API_KEY",)


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """Strip all jarvis-related env vars so tests are hermetic."""
    for name in list(os.environ):
        if name.startswith(("OPENAI", "DEEPGRAM", "ELEVENLABS", "TAVILY", "JARVIS")):
            monkeypatch.delenv(name, raising=False)
    # Re-apply the vault isolation the JARVIS_* sweep above just deleted
    # (conftest.py sets it at collection time): load_settings() now calls
    # jarvis.vault.inject_env() first, and on a dev machine with a REAL
    # data/secrets.vault, an un-isolated call would either decrypt real
    # credentials into these hermetic tests or hard-error (S6) where the
    # keychain is unavailable. A nonexistent path = inject_env no-op.
    monkeypatch.setenv("JARVIS_VAULT_PATH", str(tmp_path / "no-such.vault"))
    return monkeypatch


def _set_required(monkeypatch):
    for name in REQUIRED:
        monkeypatch.setenv(name, f"test-{name.lower()}")


def test_missing_required_key_raises_and_lists_it(clean_env):
    with pytest.raises(RuntimeError, match="DEEPGRAM_API_KEY"):
        load_settings(env_file=None)


def test_openai_api_key_is_not_required(clean_env):
    """Larry 2026-11-23: the paid OpenAI/Anthropic APIs are retired, so no
    model API key is needed to start."""
    _set_required(clean_env)
    clean_env.setenv("TAVILY_API_KEY", "tvly-test")
    settings = load_settings(env_file=None)
    assert not hasattr(settings, "openai_api_key")
    assert not hasattr(settings, "openai_base_url")


def test_only_the_speech_to_text_key_is_required(clean_env):
    """Text-to-speech is local (WS-44): the missing-keys hint names the
    Deepgram key and no TTS key."""
    from jarvis.config import REQUIRED_ENV_VARS

    assert REQUIRED_ENV_VARS == ("DEEPGRAM_API_KEY",)
    with pytest.raises(RuntimeError) as excinfo:
        load_settings(env_file=None)
    assert "Missing required environment variables: DEEPGRAM_API_KEY." in str(excinfo.value)


def test_tts_defaults_to_local_kokoro_with_no_tts_settings(clean_env):
    _set_required(clean_env)
    clean_env.setenv("TAVILY_API_KEY", "tvly-test")
    settings = load_settings(env_file=None)
    assert settings.jarvis_tts_provider == "kokoro"
    assert settings.jarvis_local_tts_voice == "bm_daniel"


def test_removed_tts_provider_value_is_a_configuration_error(clean_env):
    _set_required(clean_env)
    clean_env.setenv("JARVIS_TTS_PROVIDER", "elevenlabs")
    with pytest.raises(RuntimeError, match="ElevenLabs was removed.*kokoro or designed"):
        load_settings(env_file=None)


def test_old_tts_key_in_the_environment_is_ignored(clean_env):
    """A vault or shell that still supplies the removed key must not stop
    startup, and nothing reads it."""
    _set_required(clean_env)
    clean_env.setenv("TAVILY_API_KEY", "tvly-test")
    clean_env.setenv("ELEVENLABS_API_KEY", "left-over")
    settings = load_settings(env_file=None)
    assert not hasattr(settings, "elevenlabs_api_key")
    assert settings.jarvis_tts_provider == "kokoro"


def test_bad_timezone_raises(clean_env):
    _set_required(clean_env)
    clean_env.setenv("JARVIS_TIMEZONE", "Not/AZone")
    with pytest.raises(RuntimeError, match="Configuration error"):
        load_settings(env_file=None)


def test_valid_settings_load_with_defaults(clean_env):
    _set_required(clean_env)
    with pytest.warns(UserWarning, match="TAVILY_API_KEY"):
        settings = load_settings(env_file=None)
    assert settings.openai_model == "claude-sonnet-5"
    assert settings.jarvis_memory_profile == "claude-sonnet-5"
    assert settings.jarvis_background_profile == "claude-sonnet-5"
    assert settings.jarvis_bot_port == 7860
    assert str(settings.db_path) == "data/jarvis.db"


def test_tavily_present_suppresses_warning(clean_env, recwarn):
    _set_required(clean_env)
    clean_env.setenv("TAVILY_API_KEY", "tvly-test")
    load_settings(env_file=None)
    assert not [w for w in recwarn.list if "TAVILY" in str(w.message)]


def test_expand_env_vars(clean_env):
    clean_env.setenv("JARVIS_TEST_VAR", "expanded")
    assert expand_env_vars("a-${JARVIS_TEST_VAR}-b") == "a-expanded-b"
    # Unknown variables stay literal so misconfiguration is visible.
    assert expand_env_vars("${JARVIS_NOPE_NOPE}") == "${JARVIS_NOPE_NOPE}"
    assert expand_env_vars("no placeholders") == "no placeholders"


# --- W3 (MORTIMER_WEATHER_FAHRENHEIT_AND_RADAR_PLAN.md) -------------------


def test_units_defaults_to_imperial(clean_env):
    _set_required(clean_env)
    settings = load_settings(env_file=None)
    assert settings.jarvis_units == "imperial"


def test_units_setting_rejects_unknown_values(clean_env):
    _set_required(clean_env)
    clean_env.setenv("JARVIS_UNITS", "furlongs")
    with pytest.raises(RuntimeError, match="JARVIS_UNITS"):
        load_settings(env_file=None)


def test_units_setting_accepts_metric(clean_env):
    _set_required(clean_env)
    clean_env.setenv("JARVIS_UNITS", "metric")
    settings = load_settings(env_file=None)
    assert settings.jarvis_units == "metric"


# --- WS-39 personality ----------------------------------------------------


def test_personality_defaults_to_playful(clean_env):
    _set_required(clean_env)
    assert load_settings(env_file=None).jarvis_personality == "playful"


@pytest.mark.parametrize("raw", ["formal", " Formal "])
def test_personality_accepts_formal_normalized(clean_env, raw):
    _set_required(clean_env)
    clean_env.setenv("JARVIS_PERSONALITY", raw)
    assert load_settings(env_file=None).jarvis_personality == "formal"


def test_personality_rejects_unknown_values(clean_env):
    _set_required(clean_env)
    clean_env.setenv("JARVIS_PERSONALITY", "sarcastic")
    with pytest.raises(RuntimeError, match="JARVIS_PERSONALITY"):
        load_settings(env_file=None)


def test_units_bridged_to_child_env(clean_env):
    """W3: the same transport JARVIS_TIMEZONE already uses to reach MCP
    children — a real env var wins (setdefault precedence), matching every
    other name bridge_settings_to_env carries."""
    from jarvis.config import bridge_settings_to_env

    _set_required(clean_env)
    clean_env.setenv("JARVIS_UNITS", "metric")
    settings = load_settings(env_file=None)

    clean_env.delenv("JARVIS_UNITS", raising=False)
    bridge_settings_to_env(settings)
    assert os.environ["JARVIS_UNITS"] == "metric"


def test_units_bridge_does_not_override_real_env_var(clean_env):
    from jarvis.config import bridge_settings_to_env

    _set_required(clean_env)
    settings = load_settings(env_file=None)  # settings.jarvis_units == imperial

    clean_env.setenv("JARVIS_UNITS", "metric")  # a real override already present
    bridge_settings_to_env(settings)
    assert os.environ["JARVIS_UNITS"] == "metric"  # untouched, not overwritten


def test_memory_automation_settings_are_bridged(clean_env):
    from jarvis.config import bridge_settings_to_env

    _set_required(clean_env)
    clean_env.setenv("JARVIS_MEMORY_AUTOMATION_ENABLED", "true")
    clean_env.setenv("JARVIS_MEMORY_AUTOMATION_SHADOW", "false")
    settings = load_settings(env_file=None)
    clean_env.delenv("JARVIS_MEMORY_AUTOMATION_ENABLED", raising=False)
    clean_env.delenv("JARVIS_MEMORY_AUTOMATION_SHADOW", raising=False)

    bridge_settings_to_env(settings)

    assert os.environ["JARVIS_MEMORY_AUTOMATION_ENABLED"] == "true"
    assert os.environ["JARVIS_MEMORY_AUTOMATION_SHADOW"] == "false"


def test_memory_automation_bridge_preserves_real_env_override(clean_env):
    from jarvis.config import bridge_settings_to_env

    _set_required(clean_env)
    settings = load_settings(env_file=None)
    clean_env.setenv("JARVIS_MEMORY_AUTOMATION_ENABLED", "true")
    bridge_settings_to_env(settings)

    assert os.environ["JARVIS_MEMORY_AUTOMATION_ENABLED"] == "true"


def test_memory_automation_stage_is_ordered_and_bridged(clean_env):
    from jarvis.config import bridge_settings_to_env

    _set_required(clean_env)
    clean_env.setenv("JARVIS_MEMORY_AUTOMATION_STAGE", "explicit_preferences")
    settings = load_settings(env_file=None)
    assert settings.jarvis_memory_automation_stage == "explicit_preferences"
    clean_env.delenv("JARVIS_MEMORY_AUTOMATION_STAGE", raising=False)
    bridge_settings_to_env(settings)
    assert os.environ["JARVIS_MEMORY_AUTOMATION_STAGE"] == "explicit_preferences"


def test_memory_automation_stage_rejects_skip_to_unknown_stage(clean_env):
    _set_required(clean_env)
    clean_env.setenv("JARVIS_MEMORY_AUTOMATION_STAGE", "all_at_once")
    with pytest.raises(RuntimeError, match="JARVIS_MEMORY_AUTOMATION_STAGE"):
        load_settings(env_file=None)


def test_shared_content_gate_cannot_enable_without_command_console(clean_env):
    from jarvis.config import bridge_settings_to_env

    _set_required(clean_env)
    clean_env.setenv("JARVIS_SHARED_CONTENT_ENABLED", "true")
    clean_env.setenv("JARVIS_COMMAND_CONSOLE_ENABLED", "false")
    settings = load_settings(env_file=None)
    clean_env.delenv("JARVIS_SHARED_CONTENT_ENABLED", raising=False)
    clean_env.delenv("JARVIS_COMMAND_CONSOLE_ENABLED", raising=False)

    bridge_settings_to_env(settings)

    assert os.environ["JARVIS_COMMAND_CONSOLE_ENABLED"] == "false"
    assert os.environ["JARVIS_SHARED_CONTENT_ENABLED"] == "false"


def test_command_console_defaults_on_and_shared_content_stays_off(clean_env):
    """WS-34 C7-py (contract 2.5): the console is on unless explicitly false;
    shared content keeps its own default of off."""
    from jarvis.config import bridge_settings_to_env

    _set_required(clean_env)
    clean_env.delenv("JARVIS_SHARED_CONTENT_ENABLED", raising=False)
    clean_env.delenv("JARVIS_COMMAND_CONSOLE_ENABLED", raising=False)
    settings = load_settings(env_file=None)
    assert settings.jarvis_command_console_enabled is True

    bridge_settings_to_env(settings)

    assert os.environ["JARVIS_COMMAND_CONSOLE_ENABLED"] == "true"
    assert os.environ["JARVIS_SHARED_CONTENT_ENABLED"] == "false"


def test_settings_bridge_failure_logs_only_exception_type_and_keeps_fallback(
        clean_env, monkeypatch, caplog):
    from jarvis import config

    private_path = "/PRIVATE_CONFIG_PATH_CANARY/settings.toml"
    private_value = "PRIVATE_CONFIG_VALUE_CANARY"

    def _raise_settings():
        raise RuntimeError(f"{private_path} {private_value}")

    monkeypatch.setattr(config, "load_settings", _raise_settings)
    monkeypatch.setattr(config, "_dotenv_values", lambda: {"JARVIS_TIMEZONE": "UTC"})
    caplog.set_level(logging.WARNING, logger="jarvis.config")

    config.bridge_settings_to_env()

    assert os.environ["JARVIS_TIMEZONE"] == "UTC"
    assert "settings_env_bridge_degraded error_type=RuntimeError" in caplog.text
    assert private_path not in caplog.text
    assert private_value not in caplog.text
