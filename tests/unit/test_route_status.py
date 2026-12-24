"""The voice/routes app message (jarvis/bot/route_status.py): where hearing,
thinking and voice run, read from the built services. No pipecat, no network."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from jarvis.bot import route_status
from jarvis.bot.route_status import (
    CLOUD,
    LOCAL,
    UNKNOWN,
    place_for_url,
    speech_part,
    thinking_part,
    voice_routes_message,
)


class DeepgramFluxSTTService:
    pass


class LocalSpeechTTSService:
    def __init__(self, base_url="http://127.0.0.1:7863", voice="bm_daniel"):
        self._base_url = base_url
        self._voice = voice


class SomeNewService:
    pass


def _route(adapter, *, provider="", model="m", base_url="", route_url=None):
    return SimpleNamespace(
        model=model, provider=provider, base_url=base_url,
        route=SimpleNamespace(adapter=adapter, base_url=route_url))


SUBSCRIPTION = _route("subscription_runtime", provider="subscription", model="claude-sonnet-5-5")


class TestPlaceForUrl:
    @pytest.mark.parametrize("url", [
        "http://127.0.0.1:7863", "http://localhost:11434/v1", "http://[::1]:8000",
        "127.0.0.1:7863", "HTTP://LOCALHOST", "http://speech.localhost",
    ])
    def test_loopback_is_this_mac(self, url):
        assert place_for_url(url) == (LOCAL, True)

    @pytest.mark.parametrize("url", [
        "http://192.168.1.20:8000", "http://10.0.0.5", "http://mini.local:11434",
        "http://macmini:11434", "http://169.254.3.4",
    ])
    def test_private_network_is_local_but_not_this_mac(self, url):
        assert place_for_url(url) == (LOCAL, False)

    @pytest.mark.parametrize("url", [
        "https://api.deepgram.com", "https://api.saygm.com/v1", "https://8.8.8.8",
        "wss://api.deepgram.com/v1/listen",
    ])
    def test_public_address_is_cloud(self, url):
        assert place_for_url(url) == (CLOUD, False)

    @pytest.mark.parametrize("url", [None, "", "   ", 7, "http://", "http://[bad"])
    def test_missing_or_malformed_is_unknown(self, url):
        assert place_for_url(url) == (UNKNOWN, False)

    def test_a_public_name_that_only_starts_like_localhost_is_cloud(self):
        assert place_for_url("https://localhost.example.com") == (CLOUD, False)


class TestSpeechPart:
    def test_deepgram_is_cloud(self):
        assert speech_part(DeepgramFluxSTTService()) == {
            "where": CLOUD, "on_this_mac": False, "provider": "Deepgram", "detail": None}

    def test_deepgram_is_the_only_cloud_speech_service_known(self):
        """Speech out is local only (WS-44): no cloud TTS class is in the table."""
        assert route_status._CLOUD_SERVICES == {"DeepgramFluxSTTService": "Deepgram"}

    def test_local_speech_on_loopback_is_this_mac_and_names_the_voice(self):
        assert speech_part(LocalSpeechTTSService()) == {
            "where": LOCAL, "on_this_mac": True, "provider": "Kokoro", "detail": "bm_daniel"}

    def test_designed_voice_shows_its_own_label(self):
        svc = LocalSpeechTTSService(voice="designed:jarvis")
        svc._engine_label = "Designed voice (Qwen3-TTS)"
        assert speech_part(svc) == {
            "where": LOCAL, "on_this_mac": True,
            "provider": "Designed voice (Qwen3-TTS)", "detail": "designed:jarvis"}

    def test_local_speech_client_pointed_at_another_machine_is_not_this_mac(self):
        part = speech_part(LocalSpeechTTSService(base_url="http://192.168.1.9:7863"))
        assert (part["where"], part["on_this_mac"]) == (LOCAL, False)

    def test_local_speech_client_pointed_at_a_public_host_is_cloud(self):
        part = speech_part(LocalSpeechTTSService(base_url="https://tts.example.com"))
        assert (part["where"], part["on_this_mac"]) == (CLOUD, False)

    def test_an_unrecognised_service_is_unknown_never_local(self):
        assert speech_part(SomeNewService()) == {
            "where": UNKNOWN, "on_this_mac": False, "provider": "", "detail": None}

    def test_the_real_local_client_keeps_the_attributes_this_reads(self):
        """speech_part reads LocalSpeechTTSService._base_url and ._voice; a
        rename there must fail here, not turn the ring to 'unknown'."""
        import inspect
        import pathlib

        source = (pathlib.Path(inspect.getfile(route_status)).parent / "local_tts.py").read_text()
        assert "class LocalSpeechTTSService" in source
        assert "self._base_url = " in source
        assert "self._voice = " in source


class TestThinkingPart:
    def test_claude_subscription_is_cloud(self):
        assert thinking_part(SUBSCRIPTION) == {
            "where": CLOUD, "on_this_mac": False,
            "provider": "Claude subscription", "detail": "claude-sonnet-5-5"}

    @pytest.mark.parametrize("adapter,label", [
        ("codex_subscription_runtime", "Codex subscription"),
        ("kimi_subscription_runtime", "Kimi subscription"),
    ])
    def test_other_subscriptions_are_cloud(self, adapter, label):
        part = thinking_part(_route(adapter, provider="subscription"))
        assert (part["where"], part["provider"]) == (CLOUD, label)

    def test_the_subscription_labels_cover_every_subscription_adapter(self):
        from jarvis.model_routing import _SUBSCRIPTION_ADAPTERS

        assert set(route_status._SUBSCRIPTION_LABELS) == set(_SUBSCRIPTION_ADAPTERS)

    def test_gateway_route_is_classified_by_its_address(self):
        part = thinking_part(_route("saygm_gateway", provider="saygm",
                                    base_url="https://api.saygm.com/v1"))
        assert (part["where"], part["provider"]) == (CLOUD, "SAYGM")

    def test_local_route_without_an_address_is_local_machine_not_stated(self):
        part = thinking_part(_route("local_runtime", model="qwen"))
        assert part == {"where": LOCAL, "on_this_mac": False,
                        "provider": "Local model", "detail": "qwen"}

    def test_local_route_on_loopback_is_this_mac(self):
        part = thinking_part(_route("local_runtime", base_url="http://127.0.0.1:11434/v1"))
        assert (part["where"], part["on_this_mac"]) == (LOCAL, True)

    def test_local_route_with_a_public_address_is_unknown_not_local(self):
        part = thinking_part(_route("local_runtime", base_url="https://api.example.com"))
        assert part["where"] == UNKNOWN

    def test_api_route_with_no_address_is_unknown(self):
        assert thinking_part(_route("openai_compatible", provider="openai"))["where"] == UNKNOWN

    @pytest.mark.parametrize("resolved", [None, SimpleNamespace(), SimpleNamespace(route=None),
                                          SimpleNamespace(route=SimpleNamespace(adapter=""))])
    def test_no_route_is_unknown(self, resolved):
        assert thinking_part(resolved)["where"] == UNKNOWN


class TestMessage:
    def test_tonight_setup_local_voice_cloud_hearing_and_thinking(self):
        message = voice_routes_message(
            stt=DeepgramFluxSTTService(), voice_route=SUBSCRIPTION, tts=LocalSpeechTTSService())
        assert message["type"] == "voice/routes"
        assert [message[p]["where"] for p in ("hearing", "thinking", "voice")] == [CLOUD, CLOUD, LOCAL]
        assert message["summary"] == "Voice on this Mac · hearing and thinking in the cloud"
        assert message["providers"] == (
            "Kokoro on this Mac · Deepgram and Claude subscription in the cloud")
        assert message["detail"] == (
            "Hearing: Deepgram, in the cloud · "
            "Thinking: Claude subscription (claude-sonnet-5-5), in the cloud · "
            "Voice: Kokoro (bm_daniel), on this Mac")

    def test_all_cloud(self):
        """The speech client pointed at a public address is reported as
        cloud: where it runs is read from its URL, never assumed local."""
        message = voice_routes_message(
            stt=DeepgramFluxSTTService(), voice_route=SUBSCRIPTION,
            tts=LocalSpeechTTSService(base_url="https://speech.example.com"))
        assert message["summary"] == "Hearing, thinking and voice in the cloud"

    def test_unknown_parts_are_said_not_hidden(self):
        message = voice_routes_message(
            stt=SomeNewService(), voice_route=SUBSCRIPTION, tts=LocalSpeechTTSService())
        assert message["summary"] == (
            "Voice on this Mac · thinking in the cloud · hearing not reported")
        assert message["detail"].startswith("Hearing: not reported · ")
        assert message["providers"] == (
            "Kokoro on this Mac · Claude subscription in the cloud · hearing not reported")

    def test_the_lines_under_the_orb_stay_short(self):
        """The status line under the orb shows at most three lines in a
        260-point rail; these two are shown there, the long detail is not."""
        message = voice_routes_message(
            stt=DeepgramFluxSTTService(), voice_route=SUBSCRIPTION, tts=LocalSpeechTTSService())
        assert len(message["summary"]) <= 70
        assert len(message["providers"]) <= 90

    def test_local_on_another_machine_is_not_called_this_mac(self):
        message = voice_routes_message(
            stt=DeepgramFluxSTTService(),
            voice_route=_route("local_runtime", model="qwen"),
            tts=LocalSpeechTTSService())
        assert message["summary"] == (
            "Voice on this Mac · thinking on your own hardware · hearing in the cloud")

    def test_a_describer_that_raises_cannot_stop_the_session(self, monkeypatch):
        def boom(_subject):
            raise RuntimeError("no")

        monkeypatch.setattr(route_status, "thinking_part", boom)
        message = voice_routes_message(
            stt=DeepgramFluxSTTService(), voice_route=SUBSCRIPTION, tts=LocalSpeechTTSService())
        assert message["thinking"]["where"] == UNKNOWN
        assert message["hearing"]["where"] == CLOUD

    def test_no_address_or_credential_is_sent(self):
        message = voice_routes_message(
            stt=DeepgramFluxSTTService(), voice_route=SUBSCRIPTION,
            tts=LocalSpeechTTSService(base_url="http://user:secret@127.0.0.1:7863"))
        text = repr(message)
        assert "secret" not in text and "127.0.0.1" not in text and "http" not in text

    def test_a_long_detail_is_cut(self):
        part = speech_part(LocalSpeechTTSService(voice="v" * 500))
        assert len(part["detail"]) == 80


class TestVoiceName:
    """The voice named under the orb (Larry, 2026-12-24)."""

    def _message(self, tts):
        return voice_routes_message(
            stt=DeepgramFluxSTTService(), voice_route=SUBSCRIPTION, tts=tts)

    @pytest.mark.parametrize("voice,name", [
        ("bm_daniel", "Daniel"), ("designed:jarvis", "Jarvis"), ("jf_nezumi", "Nezumi"),
        ("", None), (None, None)])
    def test_the_chosen_voice(self, voice, name):
        assert self._message(LocalSpeechTTSService(voice=voice))["voice_name"] == name

    def test_a_stand_in_is_named_as_one_everywhere(self):
        svc = LocalSpeechTTSService(voice="designed:jarvis")
        svc._stand_in = "bm_daniel"
        message = self._message(svc)
        assert message["voice_name"] == "Daniel (Jarvis not ready)"
        assert message["voice"]["provider"] == "Kokoro"
        assert message["voice"]["detail"] == "bm_daniel"

    def test_no_speech_service_has_no_name(self):
        assert self._message(None)["voice_name"] is None

    def test_the_engine_follows_a_voice_changed_mid_session(self):
        svc = LocalSpeechTTSService(voice="bm_daniel")
        svc._engine_label = "Designed voice (Qwen3-TTS)"  # what it was built with
        assert speech_part(svc)["provider"] == "Kokoro"


def test_the_app_fixture_is_exactly_what_the_bot_sends():
    """macos/JarvisKit decodes this fixture in its own tests. Keeping it equal
    to the real message means the two sides cannot drift apart unnoticed."""
    import json
    import pathlib

    fixture = (pathlib.Path(__file__).resolve().parents[2] / "macos" / "JarvisKit" / "Tests"
               / "JarvisKitTests" / "Fixtures" / "voice_routes.json")
    frame = json.loads(fixture.read_text())
    assert frame["data"] == voice_routes_message(
        stt=DeepgramFluxSTTService(), voice_route=SUBSCRIPTION, tts=LocalSpeechTTSService())
