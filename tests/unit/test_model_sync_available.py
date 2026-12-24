"""Models the daily check tested become usable by voice (Larry, 2026-12-24)."""
import json

import pytest

from jarvis import model_routing as routing
from jarvis.bot import voice_model as vm
from jarvis.model_sync import available as av
from jarvis.model_sync import run as r
from tests.unit.test_model_sync_run import NOW, Harness, Notices, launch, pin


@pytest.fixture
def listed(tmp_path, monkeypatch):
    path = tmp_path / "available_models.json"
    monkeypatch.setattr(av, "AVAILABLE_PATH", path)
    monkeypatch.delenv(av.SWITCH, raising=False)
    monkeypatch.delenv("JARVIS_UPGRADE_MODELS", raising=False)

    def write(*models):
        path.write_text(json.dumps({"schema": 1, "models": [{"model": m} for m in models]}))
        return path
    return write


def cert(model, ok=True, at="2026-12-22T11:30:00+00:00"):
    return {"certification": {"model": model, "certified_at": at, "passed": ok,
                              "steps": [{"name": "subscription_probe", "ok": ok}]}}


def test_a_tested_model_can_be_chosen_by_voice(listed):
    asked = vm.parse_model_request("Can you change your model to Opus five point six?")
    assert vm.choose_model(asked, vm.voice_models()) is None
    listed("claude-opus-5-6")
    chosen = vm.choose_model(asked, vm.voice_models())
    assert (chosen.model, chosen.label) == ("claude-opus-5-6", "Opus 5.6")
    assert vm.choose_model(vm.ModelRequest("switch", "opus"), vm.voice_models()).model == "claude-opus-5-6"
    resolved = routing.resolve_model_route("voice_supervisor", explicit_profile="claude-opus-5-6",
                                           explicit_route="subscription")
    assert resolved.model == "claude-opus-5-6" and resolved.route.name == "subscription"


def test_the_council_and_the_registry_do_not_change(listed):
    from jarvis.agents.upgrade_agent import load_model_registry
    before = load_model_registry()
    listed("claude-opus-5-6", "claude-sonnet-5-6")
    assert load_model_registry() == before
    added = routing._load_model_registry()["profiles"]["claude-sonnet-5-6"]
    sibling = before["profiles"]["claude-sonnet-5-5"]
    assert added["discovered"] is True
    assert {k: v for k, v in added.items() if k not in {"name", "model", "identity", "label", "discovered"}} \
        == {k: v for k, v in sibling.items() if k not in {"name", "model", "identity", "label"}}


@pytest.mark.parametrize("name", ["opus", "claude-haiku-5-5", "gpt-6-astra", "claude-opus-5-6[1m]",
                                  "claude-opus-5-6\n", "../claude-opus-5-6", 5, None])
def test_only_exact_opus_sonnet_and_fable_ids_count(listed, name):
    path = listed()
    path.write_text(json.dumps({"models": [{"model": name}]}))
    assert av.load() == []


def test_a_bad_missing_or_switched_off_file_adds_nothing(listed, monkeypatch):
    path = listed("claude-opus-5-6")
    monkeypatch.setenv(av.SWITCH, "0")
    assert av.load() == []
    monkeypatch.delenv(av.SWITCH)
    for text in ("{", "[]", '{"models": 3}', '{"models": [3]}'):
        path.write_text(text)
        assert av.load() == []
    path.unlink()
    assert av.load() == []


def test_a_model_that_passed_survives_a_later_failure():
    state = {"candidates": {"a": cert("claude-opus-5-6"), "b": cert("claude-fable-5-5", ok=False)}}
    assert [m["model"] for m in av.tested_models(state)] == ["claude-opus-5-6"]
    state["candidates"]["a"] = cert("claude-opus-5-6", ok=False, at="2026-12-25T11:30:00+00:00")
    assert [m["model"] for m in av.tested_models(state)] == ["claude-opus-5-6"]


class Daily(Harness):
    receipts = {"claude-opus-5-6": "receipt_written"}
    receipt_calls = 0

    def _certify(self, cand, status_dir):
        return {**super()._certify(cand, status_dir),
                "steps": [{"name": "subscription_probe", "ok": self.cert_passed}]}

    def _receipts(self):
        self.receipt_calls += 1
        return self.receipts

    @property
    def deps(self):
        return {**super().deps, "voice_receipts": self._receipts}


def test_the_daily_run_offers_checks_and_announces_once(tmp_path):
    h, notices = Daily(pins=[pin("claude-opus-5-5", "config/a.yaml"), pin("claude-opus-5", "config/a.yaml")],
                       launches=[launch("claude-opus-5-6")]), Notices()
    report = r.run_daily(tmp_path, deps=h.deps, now=NOW, notice=notices, propose=False)
    assert report["errors"] == [] and report["available"]["new"] == ["claude-opus-5-6"]
    assert av.load(tmp_path / "available_models.json") == ["claude-opus-5-6"]
    assert 'You can now use Opus 5.6. Say "switch to Opus 5.6" to try it.' in notices.texts[0]
    assert len(h.certify_calls) == 1, "one test covers every pin the model could replace"
    r.run_daily(tmp_path, deps=h.deps, now=NOW, notice=notices, propose=False)
    assert not any("You can now use" in text for text in notices.texts[1:])


def test_a_model_without_its_voice_check_is_not_announced(tmp_path):
    h, notices = Daily(pins=[pin("claude-opus-5-5", "config/a.yaml")], launches=[launch("claude-opus-5-6")]), Notices()
    h.receipts = {"claude-opus-5-6": "refused"}
    report = r.run_daily(tmp_path, deps=h.deps, now=NOW, notice=notices, propose=False)
    assert report["available"]["new"] == [] and "You can now use" not in notices.texts[0]


def test_a_codex_update_does_not_retest_claude_models(tmp_path):
    h, notices = Daily(pins=[pin("claude-opus-5-5", "config/a.yaml")], launches=[launch("claude-opus-5-6")]), Notices()
    h.codex_version = "codex-cli 0.179.0"
    r.run_daily(tmp_path, deps=h.deps, now=NOW, notice=notices, propose=False)
    h.codex_version = "codex-cli 0.180.0"
    r.run_daily(tmp_path, deps=h.deps, now=NOW, notice=notices, propose=False)
    assert len(h.certify_calls) == 1


def test_voice_starts_on_the_configured_model_when_the_saved_one_is_gone(monkeypatch):
    from dataclasses import replace

    from jarvis.bot.pipeline import resolve_voice_route
    real = routing.resolve_policy

    def saved(workload, *args, include_preferences=True, **kwargs):
        policy = real(workload, *args, include_preferences=False, **kwargs)
        return replace(policy, profile="claude-opus-9-9") if include_preferences and not kwargs else policy
    monkeypatch.setattr(routing, "resolve_policy", saved)
    assert resolve_voice_route().model == real("voice_supervisor", include_preferences=False).profile
