"""Build the live supervisor fixture offline, so a broken one fails before a release."""
import pytest
from pydantic import ValidationError

from jarvis.config import Settings
from tests.integration import test_orchestrator_live as live

stack = live.stack


@pytest.fixture(autouse=True)
def no_hearing_settings(monkeypatch):
    for name in ("DEEPGRAM_API_KEY", "JARVIS_STT_PROVIDER", "JARVIS_LOCAL_ASR_DIR"):
        monkeypatch.delenv(name, raising=False)


async def test_live_fixture_starts_without_a_key_model_or_request(stack):
    settings, orchestrator, calls = stack
    assert orchestrator is not None and calls == []
    assert settings.deepgram_api_key == ""
    assert (settings.jarvis_stt_provider, settings.jarvis_local_asr_dir) == ("local", None)
    names = [tool["function"]["name"] for tool in orchestrator._registry.openai_tools()]
    assert tuple(names) == live.TOOLS


def test_runtime_default_still_requires_a_cloud_hearing_key():
    assert Settings.model_fields["jarvis_stt_provider"].default == "deepgram"
    with pytest.raises(ValidationError, match="DEEPGRAM_API_KEY required"):
        Settings(_env_file=None, deepgram_api_key="")
