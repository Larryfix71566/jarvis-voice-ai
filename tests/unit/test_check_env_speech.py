"""scripts/check_env.py's text-to-speech section (WS-44, closure plan 10.4
row 11): no TTS key is required, the provider setting is checked with the
bot's own rule, and the local speech service is probed on GET /health.

scripts/ is not a package, so the module is loaded from its file path, as in
test_check_env_github.py. No network: http_status is replaced.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "scripts" / "check_env.py"


@pytest.fixture
def check_env():
    """Fresh module per test so the module-level `failures` list never leaks."""
    spec = importlib.util.spec_from_file_location("check_env_speech_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _probe(check_env, monkeypatch, answer):
    calls = []

    def fake_http_status(url, headers=None, method="GET", payload=None,
                         read_limit=4096, timeout=check_env.TIMEOUT):
        calls.append({"url": url, "method": method, "timeout": timeout})
        return answer

    monkeypatch.setattr(check_env, "http_status", fake_http_status)
    return calls


def test_only_the_speech_to_text_key_is_required(check_env):
    assert check_env.REQUIRED_VARS == ["DEEPGRAM_API_KEY"]
    for env in ({}, {"JARVIS_TTS_PROVIDER": "kokoro"}, {"JARVIS_TTS_PROVIDER": "designed"}):
        assert check_env.required_vars(env) == ["DEEPGRAM_API_KEY"]


def test_service_answering_is_two_pass_lines(check_env, monkeypatch, capsys):
    calls = _probe(check_env, monkeypatch, (
        200, '{"ok": true, "engine": "kokoro-onnx+qwen3-tts", "sample_rate": 24000,'
             ' "designed": {"designed:jarvis": "ready"}}'))
    check_env.check_local_speech({})
    out = capsys.readouterr().out
    assert "[PASS] Text-to-speech provider — kokoro, voice bm_daniel (local; no key needed)" in out
    assert "[PASS] Local speech service — answering at http://127.0.0.1:7863" in out
    assert "engine kokoro-onnx+qwen3-tts" in out and "designed:jarvis ready" in out
    assert check_env.failures == []
    assert calls == [{"url": "http://127.0.0.1:7863/health", "method": "GET", "timeout": 2}]


def test_service_not_running_is_a_warn_that_names_run_sh(check_env, monkeypatch, capsys):
    _probe(check_env, monkeypatch, (None, "Connection refused"))
    check_env.check_local_speech({"JARVIS_TTS_PROVIDER": "designed"})
    out = capsys.readouterr().out
    assert "[PASS] Text-to-speech provider — designed, voice designed:jarvis" in out
    assert "[WARN] Local speech service" in out
    assert "services/mortimer-speech/run.sh" in out
    assert "[FAIL]" not in out and check_env.failures == []


def test_service_answering_with_an_error_status_is_a_warn(check_env, monkeypatch, capsys):
    _probe(check_env, monkeypatch, (500, ""))
    check_env.check_local_speech({})
    out = capsys.readouterr().out
    assert "[WARN] Local speech service — HTTP 500" in out
    assert check_env.failures == []


def test_configured_url_is_the_one_probed(check_env, monkeypatch, capsys):
    calls = _probe(check_env, monkeypatch, (200, "{}"))
    check_env.check_local_speech({"JARVIS_LOCAL_TTS_URL": "http://127.0.0.1:9911/"})
    assert calls[0]["url"] == "http://127.0.0.1:9911/health"
    assert "[PASS] Local speech service" in capsys.readouterr().out


def test_removed_provider_value_fails_with_the_bots_message(check_env, monkeypatch, capsys):
    calls = _probe(check_env, monkeypatch, (200, "{}"))
    check_env.check_local_speech({"JARVIS_TTS_PROVIDER": "elevenlabs"})
    out = capsys.readouterr().out
    assert "[FAIL] Text-to-speech provider" in out
    assert "ElevenLabs was removed" in out and "kokoro or designed" in out
    assert check_env.failures == ["Text-to-speech provider"]
    assert calls == []  # nothing to probe for a setting the bot refuses


def test_empty_voice_fails_like_startup_does(check_env, monkeypatch, capsys):
    _probe(check_env, monkeypatch, (200, "{}"))
    check_env.check_local_speech({"JARVIS_LOCAL_TTS_VOICE": ""})
    out = capsys.readouterr().out
    assert "[FAIL] Text-to-speech provider" in out and "JARVIS_LOCAL_TTS_VOICE" in out


def test_an_old_tts_key_in_the_environment_changes_nothing(check_env, monkeypatch, capsys):
    """No key is read for text-to-speech, present or not."""
    calls = _probe(check_env, monkeypatch, (200, "{}"))
    check_env.check_local_speech({"ELEVENLABS_API_KEY": "left-over"})
    out = capsys.readouterr().out
    assert "left-over" not in out and "[FAIL]" not in out
    assert [c["url"] for c in calls] == ["http://127.0.0.1:7863/health"]


def test_main_runs_the_speech_check_and_no_cloud_tts_probe():
    source = MODULE_PATH.read_text(encoding="utf-8")
    main_body = source.split("def main()")[1]
    assert "check_local_speech(env)" in main_body
    assert "elevenlabs" not in source.lower()
