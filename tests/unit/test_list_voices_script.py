"""scripts/list_voices.py (WS-44): prints the local voice catalog and, when
the local speech service answers, which catalog voices it offers. No
network: the HTTP fetch is replaced."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "scripts" / "list_voices.py"

CATALOG = {"default": "jarvis", "voices": [
    {"id": "jarvis", "label": "Jarvis (designed, local)", "local_voice": "designed:jarvis"},
    {"id": "daniel", "label": "Daniel (Kokoro, British male)", "local_voice": "bm_daniel"},
]}


@pytest.fixture
def list_voices():
    spec = importlib.util.spec_from_file_location("list_voices_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_it_reads_the_real_catalog(list_voices):
    assert list_voices.load_catalog() == CATALOG


def test_catalog_is_printed_when_the_service_does_not_answer(list_voices):
    lines = list_voices.render(CATALOG, "http://127.0.0.1:7863", None)
    assert lines[0] == "Voice catalog (config/voices.yaml), default: jarvis"
    assert lines[1] == "jarvis | Jarvis (designed, local) | designed:jarvis"
    assert lines[2] == "daniel | Daniel (Kokoro, British male) | bm_daniel"
    assert "did not answer GET http://127.0.0.1:7863/voices within 2 s" in lines[3]
    assert "services/mortimer-speech/run.sh" in lines[3]


def test_offered_voices_are_marked_with_the_designed_state(list_voices):
    offered = (["bm_daniel", "bm_george", "designed:jarvis"], {"designed:jarvis": "cold"})
    lines = list_voices.render(CATALOG, "http://127.0.0.1:7863", offered)
    assert lines[1].endswith("| designed:jarvis | offered (cold)")
    assert lines[2].endswith("| bm_daniel | offered")
    assert "offers 3 voice(s)" in lines[3]


def test_a_voice_the_service_lacks_is_marked(list_voices):
    lines = list_voices.render(CATALOG, "http://127.0.0.1:7863", (["bm_daniel"], {}))
    assert lines[1].endswith("| designed:jarvis | NOT offered")


def test_service_answer_is_read_from_voices_and_health(list_voices):
    asked = []

    def fetch(url):
        asked.append(url)
        if url.endswith("/voices"):
            return {"voices": ["bm_daniel", "designed:jarvis"], "sample_rate": 24000}
        return {"ok": True, "designed": {"designed:jarvis": "ready"}}

    assert list_voices.service_voices("http://h:1", fetch) == (
        ["bm_daniel", "designed:jarvis"], {"designed:jarvis": "ready"})
    assert asked == ["http://h:1/voices", "http://h:1/health"]


def test_no_or_wrong_shaped_answer_is_none(list_voices):
    assert list_voices.service_voices("http://h:1", lambda url: None) is None
    assert list_voices.service_voices("http://h:1", lambda url: {"voices": "x"}) is None


def test_unreachable_service_is_none_not_an_exception(list_voices):
    assert list_voices.get_json("http://127.0.0.1:9/voices", timeout=1.0) is None


def test_service_url_precedence(list_voices, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("JARVIS_LOCAL_TTS_URL=http://127.0.0.1:9001/\n")
    missing = tmp_path / "none.env"
    assert list_voices.service_url({}, missing) == "http://127.0.0.1:7863"
    assert list_voices.service_url({}, env_file) == "http://127.0.0.1:9001"
    assert list_voices.service_url(
        {"JARVIS_LOCAL_TTS_URL": "http://127.0.0.1:9002"}, env_file) == "http://127.0.0.1:9002"


def test_main_prints_the_catalog_with_the_service_down(list_voices, monkeypatch, capsys):
    monkeypatch.setattr(list_voices, "service_voices", lambda base_url: None)
    monkeypatch.setattr(list_voices, "service_url", lambda: "http://127.0.0.1:7863")
    assert list_voices.main() == 0
    out = capsys.readouterr().out
    assert "jarvis | Jarvis (designed, local) | designed:jarvis" in out
    assert "did not answer" in out


def test_it_uses_stdlib_http_and_reads_no_key(list_voices):
    source = MODULE_PATH.read_text(encoding="utf-8")
    assert "import httpx" not in source and "import requests" not in source
    assert "api_key" not in source.lower() and "load_settings" not in source
