"""Unit tests for jarvis/bot/voice_switch.py (plan Phase 5 Tests; closure
plan 10.4 row 10: set_voice works again, against the local speech service).

No network: the speech service's answer is injected, except in the two
tests of `fetch_service_voices` itself, which use an in-process HTTP server
shaped like services/mortimer-speech/mortimer_speech.py's /voices and /health.
"""
from __future__ import annotations

import asyncio

import pytest

from jarvis.bot.voice_switch import (
    VOICE_NOT_OFFERED_MESSAGE,
    VOICE_SERVICE_UNREACHABLE_MESSAGE,
    VOICE_UNUSABLE_MESSAGE,
    ServiceVoices,
    VoiceSwitcher,
    available_list,
    build_set_voice_tool,
    catalog_id_for_voice,
    catalog_summary,
    fetch_service_voices,
    load_voice_catalog,
    resolve_voice,
)

CATALOG = {
    "default": "rachel",
    "voices": [
        {"id": "rachel", "local_voice": "af_rachel",
         "label": "Rachel (calm, American female)"},
        {"id": "george", "local_voice": "bm_george",
         "label": "George (warm, British male)"},
        {"id": "eric", "local_voice": "designed:eric",
         "label": "Eric (smooth, trustworthy American male)"},
    ],
}
OFFERED = ServiceVoices(
    voices=("af_rachel", "bm_george", "designed:eric"),
    designed={"designed:eric": "ready"})


def _switcher(answer=OFFERED, *, active="af_rachel", catalog=CATALOG):
    """A switcher with a recorded frame sink and a canned service answer."""
    pushed: list = []
    asked: list = []

    async def push(frame):
        pushed.append(frame)

    async def fetch(base_url, designed=True):
        asked.append((base_url, designed))
        return answer

    switcher = VoiceSwitcher(catalog, push_frame=push, active_voice=active,
                             base_url="http://127.0.0.1:7863", fetch=fetch)
    return switcher, pushed, asked


class TestResolution:
    def test_exact_id(self):
        assert resolve_voice("george", CATALOG)["local_voice"] == "bm_george"

    def test_id_case_insensitive(self):
        assert resolve_voice("RACHEL", CATALOG)["id"] == "rachel"

    def test_label_substring(self):
        assert resolve_voice("british", CATALOG)["id"] == "george"

    def test_label_substring_case_insensitive(self):
        assert resolve_voice("TRUSTWORTHY", CATALOG)["id"] == "eric"

    def test_unknown_returns_none(self):
        assert resolve_voice("darth vader", CATALOG) is None

    def test_empty_returns_none(self):
        assert resolve_voice("", CATALOG) is None

    def test_catalog_id_for_a_local_voice(self):
        assert catalog_id_for_voice(CATALOG, "bm_george") == "george"
        assert catalog_id_for_voice(CATALOG, "bf_emma") is None
        assert catalog_id_for_voice(CATALOG, None) is None


class TestSwitch:
    async def test_switches_and_pushes_the_local_voice(self):
        pytest.importorskip("pipecat")
        from pipecat.frames.frames import TTSUpdateSettingsFrame

        switcher, pushed, asked = _switcher()
        result = await switcher.switch("george")
        assert result.ok and result.reason == "switched"
        assert result.message == "Voice switched to George (warm, British male)."
        # A Kokoro preset: the load states are not asked for (one request).
        assert asked == [("http://127.0.0.1:7863", False)]
        assert len(pushed) == 1 and isinstance(pushed[0], TTSUpdateSettingsFrame)
        # The typed delta, not the deprecated dict form.
        assert pushed[0].delta.voice == "bm_george"
        assert not pushed[0].settings
        assert switcher.active_voice == "bm_george"
        assert switcher.current == "george"

    async def test_unknown_voice_keeps_its_refusal_and_asks_nobody(self):
        switcher, pushed, asked = _switcher()
        result = await switcher.switch("morgan")
        assert not result.ok and result.reason == "unknown_voice"
        assert "I don't have a voice called 'morgan'" in result.message
        assert "rachel, george, eric" in result.message
        assert pushed == [] and asked == []
        assert switcher.current == "rachel"

    async def test_service_unreachable_refuses_and_changes_nothing(self):
        switcher, pushed, _ = _switcher(None)
        result = await switcher.switch("george")
        assert (result.ok, result.reason) == (False, "unreachable")
        assert result.message == VOICE_SERVICE_UNREACHABLE_MESSAGE
        assert pushed == []
        assert switcher.active_voice == "af_rachel" and switcher.current == "rachel"

    async def test_voice_not_offered_refuses_and_changes_nothing(self):
        switcher, pushed, _ = _switcher(ServiceVoices(voices=("af_rachel",), designed={}))
        result = await switcher.switch("george")
        assert (result.ok, result.reason) == (False, "not_offered")
        assert result.message == VOICE_NOT_OFFERED_MESSAGE
        assert pushed == [] and switcher.current == "rachel"

    async def test_catalog_row_without_local_voice_is_not_offered(self):
        catalog = {"default": "x", "voices": [{"id": "x", "label": "X"}]}
        switcher, pushed, _ = _switcher(catalog=catalog)
        result = await switcher.switch("x")
        assert result.message == VOICE_NOT_OFFERED_MESSAGE and pushed == []

    @pytest.mark.parametrize("state", [
        "failed: model missing", "failed: local voice or effects unavailable"])
    async def test_failed_designed_voice_refuses_and_changes_nothing(self, state):
        answer = ServiceVoices(voices=OFFERED.voices, designed={"designed:eric": state})
        switcher, pushed, _ = _switcher(answer)
        result = await switcher.switch("eric")
        assert (result.ok, result.reason) == (False, "unusable")
        assert result.message == VOICE_UNUSABLE_MESSAGE
        assert pushed == [] and switcher.current == "rachel"

    @pytest.mark.parametrize("state", ["ready", "cold", "loading"])
    async def test_designed_voice_that_can_load_is_accepted(self, state):
        """cold and loading are usable: the TTS client asks the service to
        warm the voice and speaks the fallback voice until it is ready."""
        answer = ServiceVoices(voices=OFFERED.voices, designed={"designed:eric": state})
        switcher, pushed, asked = _switcher(answer)
        result = await switcher.switch("eric")
        assert result.ok and pushed[0].delta.voice == "designed:eric"
        assert switcher.current == "eric"
        # A designed voice: the load states are asked for.
        assert asked == [("http://127.0.0.1:7863", True)]

    async def test_designed_voice_with_unreadable_states_is_refused(self):
        """GET /voices answered but GET /health did not: "usable" is not
        established for a designed voice, so nothing changes."""
        answer = ServiceVoices(voices=OFFERED.voices, designed=None)
        switcher, pushed, _ = _switcher(answer)
        result = await switcher.switch("eric")
        assert result.message == VOICE_SERVICE_UNREACHABLE_MESSAGE and pushed == []
        # A Kokoro preset does not need the states.
        assert (await switcher.switch("george")).ok

    async def test_refusals_are_fixed_sentences(self):
        for sentence in (VOICE_SERVICE_UNREACHABLE_MESSAGE, VOICE_NOT_OFFERED_MESSAGE,
                         VOICE_UNUSABLE_MESSAGE):
            assert "{" not in sentence and sentence.endswith(".")
        assert len({VOICE_SERVICE_UNREACHABLE_MESSAGE, VOICE_NOT_OFFERED_MESSAGE,
                    VOICE_UNUSABLE_MESSAGE}) == 3

    async def test_default_fetch_is_looked_up_at_call_time(self, monkeypatch):
        """With no injected fetch the module's fetch_service_voices is used,
        so a wiring test can replace it."""
        from jarvis.bot import voice_switch

        calls = []

        async def fake_fetch(base_url, timeout_s=voice_switch.SERVICE_TIMEOUT_S, *, designed=True):
            calls.append(base_url)
            return OFFERED

        async def push(frame):
            return None

        switcher = VoiceSwitcher(CATALOG, push_frame=push, active_voice="af_rachel")
        monkeypatch.setattr(voice_switch, "fetch_service_voices", fake_fetch)
        assert (await switcher.switch("george")).ok
        assert calls == ["http://127.0.0.1:7863"]  # the default address


class TestCurrent:
    def test_catalog_id_when_an_entry_has_the_active_voice(self):
        assert _switcher(active="designed:eric")[0].current == "eric"

    def test_raw_local_voice_when_no_entry_has_it(self):
        assert _switcher(active="bf_emma")[0].current == "bf_emma"

    def test_empty_when_nothing_is_active(self):
        assert _switcher(active=None)[0].current == ""


class TestHandler:
    async def test_tool_confirms_through_the_same_switcher(self):
        switcher, pushed, _ = _switcher()
        schema, handler = build_set_voice_tool(switcher)
        assert schema["function"]["name"] == "set_voice"
        assert await handler({"voice": "george"}) == (
            "Voice switched to George (warm, British male).")
        assert len(pushed) == 1 and switcher.current == "george"

    async def test_tool_returns_the_fixed_refusal(self):
        switcher, pushed, _ = _switcher(None)
        _, handler = build_set_voice_tool(switcher)
        assert await handler({"voice": "george"}) == VOICE_SERVICE_UNREACHABLE_MESSAGE
        assert pushed == []

    async def test_unknown_voice_error_lists_available(self):
        switcher, pushed, _ = _switcher()
        _, handler = build_set_voice_tool(switcher)
        result = await handler({"voice": "morgan"})
        assert "I don't have a voice called 'morgan'" in result
        assert "rachel, george, eric" in result
        assert pushed == []

    async def test_tool_announces_the_current_voice_after_a_switch(self):
        """Review follow-up 2: after a switch made through the tool the app is
        told (the pipeline passes its voice/current sender as `announce`). It
        is called once, after the switch, when the new voice is in effect."""
        switcher, pushed, _ = _switcher()
        seen: list[str] = []

        async def announce():
            seen.append(switcher.current)

        _, handler = build_set_voice_tool(switcher, announce=announce)
        assert await handler({"voice": "george"}) == (
            "Voice switched to George (warm, British male).")
        assert seen == ["george"] and len(pushed) == 1

    async def test_tool_announces_nothing_when_nothing_changed(self):
        for answer, query in ((None, "george"), (OFFERED, "morgan")):
            switcher, _, _ = _switcher(answer)
            seen: list[str] = []

            async def announce():
                seen.append(switcher.current)

            _, handler = build_set_voice_tool(switcher, announce=announce)
            await handler({"voice": query})
            assert seen == []

    async def test_a_failed_announcement_does_not_change_the_answer(self, caplog):
        switcher, _, _ = _switcher()

        async def announce():
            raise RuntimeError("PRIVATE_CANARY_announce_7c1e")

        _, handler = build_set_voice_tool(switcher, announce=announce)
        with caplog.at_level("WARNING", logger="jarvis.bot.voice_switch"):
            assert await handler({"voice": "george"}) == (
                "Voice switched to George (warm, British male).")
        assert switcher.current == "george"
        assert "voice_current_send_failed error_type=RuntimeError" in caplog.text
        assert "PRIVATE_CANARY" not in caplog.text

    def test_tool_description_names_no_provider(self):
        from jarvis.bot.voice_switch import SET_VOICE_SCHEMA

        assert "eleven" not in str(SET_VOICE_SCHEMA).lower()


class TestSerialisation:
    """Review follow-up 1 and 3c. The switcher itself runs one switch at a
    time, in arrival order, whoever calls it; and a cancellation cannot leave
    the pushed frame and the recorded voice disagreeing."""

    @staticmethod
    def _timed(delays):
        pushed: list = []

        async def push(frame):
            pushed.append(frame.delta.voice)

        async def fetch(base_url, designed=True):
            await asyncio.sleep(delays.pop(0))
            return OFFERED

        return VoiceSwitcher(CATALOG, push_frame=push, active_voice="af_rachel",
                             fetch=fetch), pushed

    async def test_a_slow_tool_switch_does_not_overtake_a_later_switch(self):
        """The reviewer's probe: a slow set_voice tool switch started first, a
        fast switch (the app's voice/set) second. The later one must be the
        one in effect, and what `current` reports must be the voice whose
        frame was pushed last."""
        switcher, pushed = self._timed([0.3, 0.01])
        _, handler = build_set_voice_tool(switcher)
        tool = asyncio.create_task(handler({"voice": "eric"}))
        await asyncio.sleep(0.02)   # the tool's switch is waiting on the service
        app = asyncio.create_task(switcher.switch("george"))
        await asyncio.gather(tool, app)
        assert pushed == ["designed:eric", "bm_george"]
        assert switcher.active_voice == pushed[-1] == "bm_george"
        assert switcher.current == "george"

    async def test_switches_apply_in_arrival_order(self):
        switcher, pushed = self._timed([0.2, 0.05, 0.0])
        tasks = [asyncio.create_task(switcher.switch(q))
                 for q in ("george", "eric", "rachel")]
        results = await asyncio.gather(*tasks)
        assert [r.reason for r in results] == ["switched"] * 3
        assert pushed == ["bm_george", "designed:eric", "af_rachel"]
        assert switcher.current == "rachel"

    async def test_a_refusal_releases_the_turn(self):
        switcher, pushed = self._timed([0.0, 0.0])
        assert (await switcher.switch("morgan")).reason == "unknown_voice"
        assert (await switcher.switch("george")).ok
        assert pushed == ["bm_george"]

    async def test_cancel_while_the_frame_is_pushed_keeps_state_in_step(self):
        """A caller cancelled after the settings frame has gone into the
        pipeline, while the push is still awaited: the recorded voice must be
        the one the frame set. The next switch then waits for that step."""
        pushed: list = []
        entered = asyncio.Event()
        release = asyncio.Event()

        async def push(frame):
            pushed.append(frame.delta.voice)   # the frame is in the pipeline
            entered.set()
            await release.wait()               # ...and the push has not returned

        async def fetch(base_url, designed=True):
            return OFFERED

        switcher = VoiceSwitcher(CATALOG, push_frame=push, active_voice="af_rachel",
                                 fetch=fetch)
        task = asyncio.create_task(switcher.switch("george"))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        await asyncio.sleep(0.02)
        assert not task.done()                 # waiting for the pair, lock held
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        assert pushed == ["bm_george"]
        assert switcher.active_voice == "bm_george" and switcher.current == "george"
        # The lock was released: a later switch still works.
        assert (await asyncio.wait_for(switcher.switch("rachel"), 2)).ok
        assert switcher.active_voice == pushed[-1] == "af_rachel"

    async def test_repeated_cancel_keeps_queued_switch_behind_pending_push(self):
        from pipecat.frames.frames import TTSUpdateSettingsFrame

        entered, release = asyncio.Event(), asyncio.Event()
        pushed = []

        async def push(frame):
            assert isinstance(frame, TTSUpdateSettingsFrame)
            pushed.append(frame.delta.voice)
            if len(pushed) == 1:
                entered.set()
                await release.wait()

        async def fetch(base_url, designed=True):
            return OFFERED

        switcher = VoiceSwitcher(CATALOG, push_frame=push, active_voice="af_rachel",
                                 fetch=fetch)
        first = asyncio.create_task(switcher.switch("george"))
        await asyncio.wait_for(entered.wait(), 2)
        second = asyncio.create_task(switcher.switch("eric"))
        try:
            for _ in range(3):
                first.cancel()
                await asyncio.sleep(0)  # Deliver each cancellation separately.
            blocked = not first.done() and pushed == ["bm_george"]
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(first, 2)
        assert (await asyncio.wait_for(second, 2)).ok
        assert blocked
        assert pushed == ["bm_george", "designed:eric"]
        assert switcher.active_voice == pushed[-1]

    async def test_a_push_that_fails_after_the_caller_is_cancelled_is_logged_by_type(
            self, caplog):
        """Review of PR #507: once the caller is cancelled nothing else awaits
        the shielded step, so a push that then fails must be read and logged
        (error type only), not left for asyncio to report as "Task exception
        was never retrieved" with its text."""
        import gc

        entered = asyncio.Event()
        release = asyncio.Event()

        failures = [RuntimeError("PRIVATE_CANARY_late_push_7c1e")]

        async def push(frame):
            entered.set()
            await release.wait()
            if failures:
                raise failures.pop()

        async def fetch(base_url, designed=True):
            return OFFERED

        switcher = VoiceSwitcher(CATALOG, push_frame=push, active_voice="af_rachel",
                                 fetch=fetch)
        with caplog.at_level("WARNING"):
            task = asyncio.create_task(switcher.switch("george"))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            await asyncio.sleep(0.02)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
            await asyncio.sleep(0.02)
            gc.collect()
            await asyncio.sleep(0.02)
        assert "voice_switch_apply_failed error_type=RuntimeError" in caplog.text
        assert "never retrieved" not in caplog.text
        assert "PRIVATE_CANARY" not in caplog.text
        assert switcher.active_voice == "af_rachel"
        # The lock was released: the next switch goes through.
        assert (await asyncio.wait_for(switcher.switch("eric"), 2)).ok

    async def test_cancel_while_waiting_for_the_service_changes_nothing(self):
        switcher, pushed = self._timed([30.0, 0.0])
        task = asyncio.create_task(switcher.switch("george"))
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert pushed == [] and switcher.active_voice == "af_rachel"
        assert (await asyncio.wait_for(switcher.switch("eric"), 2)).ok

    async def test_a_failed_push_changes_nothing_and_releases_the_turn(self):
        calls: list = []

        async def push(frame):
            calls.append(frame.delta.voice)
            if len(calls) == 1:
                raise RuntimeError("queue closed")

        async def fetch(base_url, designed=True):
            return OFFERED

        switcher = VoiceSwitcher(CATALOG, push_frame=push, active_voice="af_rachel",
                                 fetch=fetch)
        with pytest.raises(RuntimeError):
            await switcher.switch("george")
        assert switcher.active_voice == "af_rachel"
        assert (await asyncio.wait_for(switcher.switch("eric"), 2)).ok
        assert switcher.active_voice == "designed:eric"


class TestFetch:
    """fetch_service_voices against an in-process server with the real
    service's response shapes."""

    @pytest.fixture
    async def service(self):
        aiohttp = pytest.importorskip("aiohttp")
        from aiohttp import web

        state = {"voices": ["bm_daniel", "bm_george", "designed:jarvis"],
                 "health": {"ok": True, "engine": "kokoro-onnx+qwen3-tts",
                            "sample_rate": 24000,
                            "designed": {"designed:jarvis": "cold"}},
                 "health_status": 200, "paths": []}

        async def voices(request):
            state["paths"].append("/voices")
            return web.json_response({"voices": state["voices"], "sample_rate": 24000})

        async def health(request):
            state["paths"].append("/health")
            return web.json_response(state["health"], status=state["health_status"])

        app = web.Application()
        app.router.add_get("/voices", voices)
        app.router.add_get("/health", health)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        state["url"] = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
        assert aiohttp  # imported for the skip above
        yield state
        await runner.cleanup()

    async def test_reads_voices_and_designed_states(self, service):
        got = await fetch_service_voices(service["url"] + "/")
        assert got == ServiceVoices(
            voices=("bm_daniel", "bm_george", "designed:jarvis"),
            designed={"designed:jarvis": "cold"})
        assert service["paths"] == ["/voices", "/health"]

    async def test_kokoro_only_service_has_no_designed_map(self, service):
        service["health"] = {"ok": True, "engine": "kokoro-onnx", "sample_rate": 24000}
        service["voices"] = ["bm_daniel"]
        assert await fetch_service_voices(service["url"]) == ServiceVoices(
            voices=("bm_daniel",), designed={})

    async def test_health_failure_leaves_states_unknown(self, service):
        service["health_status"] = 500
        got = await fetch_service_voices(service["url"])
        assert got is not None and got.designed is None

    async def test_without_designed_only_voices_is_asked(self, service):
        """Review finding M1: a Kokoro switch is one request, not two."""
        got = await fetch_service_voices(service["url"], designed=False)
        assert got == ServiceVoices(
            voices=("bm_daniel", "bm_george", "designed:jarvis"), designed=None)
        assert service["paths"] == ["/voices"]

    async def test_a_kokoro_switch_makes_one_request_and_a_designed_one_two(self, service):
        async def push(frame):
            return None

        switcher = VoiceSwitcher(load_voice_catalog(), push_frame=push,
                                 active_voice="designed:jarvis", base_url=service["url"])
        assert (await switcher.switch("daniel")).ok
        assert service["paths"] == ["/voices"]
        service["paths"].clear()
        assert (await switcher.switch("jarvis")).ok
        assert service["paths"] == ["/voices", "/health"]

    async def test_unreachable_is_none_not_an_exception(self):
        assert await fetch_service_voices("http://127.0.0.1:9", timeout_s=1.0) is None

    async def test_a_wrong_shaped_answer_is_none(self, service):
        service["voices"] = "not-a-list"
        assert await fetch_service_voices(service["url"]) is None

    def test_the_wait_is_two_seconds(self):
        from jarvis.bot import voice_switch

        assert voice_switch.SERVICE_TIMEOUT_S == 2.0

    async def test_end_to_end_with_the_real_fetch(self, service):
        """The switcher with its default fetch against the fake service."""
        pushed = []

        async def push(frame):
            pushed.append(frame)

        catalog = load_voice_catalog()
        switcher = VoiceSwitcher(catalog, push_frame=push, active_voice="bm_daniel",
                                 base_url=service["url"])
        assert switcher.current == "daniel"
        result = await switcher.switch("jarvis")
        assert result.ok and pushed[0].delta.voice == "designed:jarvis"
        assert switcher.current == "jarvis"
        service["health"]["designed"]["designed:jarvis"] = "failed: boom"
        assert (await switcher.switch("daniel")).ok
        refused = await switcher.switch("jarvis")
        assert refused.message == VOICE_UNUSABLE_MESSAGE
        assert switcher.current == "daniel" and len(pushed) == 2


class TestRepoCatalog:
    def test_voices_yaml_is_the_two_entry_local_catalog(self):
        catalog = load_voice_catalog()
        assert catalog["default"] == "jarvis"
        assert catalog["voices"] == [
            {"id": "jarvis", "label": "Jarvis (designed, local)",
             "local_voice": "designed:jarvis"},
            {"id": "daniel", "label": "Daniel (Kokoro, British male)",
             "local_voice": "bm_daniel"},
        ]

    def test_voices_yaml_rows_are_well_formed(self):
        catalog = load_voice_catalog()
        assert catalog["default"] in {v["id"] for v in catalog["voices"]}
        for v in catalog["voices"]:
            assert set(v) == {"id", "label", "local_voice"}
            assert v["id"] == v["id"].lower()
            assert " " not in v["id"]
            assert v["local_voice"] and v["label"]

    def test_voices_yaml_says_it_is_hand_maintained(self):
        from jarvis.bot.voice_switch import VOICES_PATH

        text = VOICES_PATH.read_text(encoding="utf-8")
        assert "HAND-MAINTAINED" in text and "GENERATED" not in text
        assert "GET http://127.0.0.1:7863/voices" in text

    def test_catalog_entries_match_the_provider_voices(self):
        """The two starting voices each have an entry, so the app is told a
        catalog id on connect under either provider's defaults."""
        from jarvis.bot import providers

        catalog = load_voice_catalog()
        assert catalog_id_for_voice(catalog, providers.DESIGNED_VOICE_ID) == "jarvis"
        assert catalog_id_for_voice(catalog, providers.DEFAULT_LOCAL_TTS_VOICE) == "daniel"

    def test_summary_format(self):
        assert "- rachel: Rachel (calm, American female)" in catalog_summary(CATALOG)

    def test_available_list(self):
        assert available_list(CATALOG) == "rachel, george, eric"
