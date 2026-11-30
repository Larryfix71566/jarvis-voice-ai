"""The Kimi subscription route (Larry 2026-11-30): "no api for platforms where
we already have a subscription established" and "establish the use of our
subscriptions for the council as well".

The Kimi Code CLI is never launched here: a fake process stands in for it.
Facts about the CLI (argv-only prompt, stream-json events, agent-file
frontmatter) were read from the published 2.8.1 bundle; whether the real
binary behaves that way is what scripts/verify_kimi_subscription_capability.py
proves on the Mac.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from jarvis import model_routing as routing
from jarvis import subscription as S

ROOT = Path(__file__).resolve().parents[2]
MODEL = "kimi-code/kimi-for-coding"
IDENTITY = {"path": "/fixture/kimi", "sha256": "c" * 64, "version": "2.8.1"}


def _stream(*events) -> str:
    return "\n".join(json.dumps(e) for e in events) + "\n"


VERSION = {"role": "meta", "type": "system.version", "version": "2.8.1"}
RESUME = {"role": "meta", "type": "session.resume_hint", "session_id": "s"}
ANSWER = {"role": "assistant", "content": "answer"}


# --- stream-json parser -----------------------------------------------------

def test_parser_returns_the_one_assistant_answer():
    assert S._kimi_text(_stream(VERSION, ANSWER, RESUME)) == "answer"


def test_parser_allows_an_answer_after_a_retry():
    retry = {"role": "meta", "type": "turn.step.retrying"}
    assert S._kimi_text(_stream(VERSION, retry, ANSWER, RESUME)) == "answer"


@pytest.mark.parametrize("events,category", [
    ((VERSION, {"role": "assistant", "content": "", "tool_calls": [{"id": "x"}]}, ANSWER, RESUME),
     "capability"),
    ((VERSION, {"role": "tool", "content": "ran"}, ANSWER, RESUME), "capability"),
    ((VERSION, ANSWER, ANSWER, RESUME), "malformed_output"),  # a hook's extra line
    ((VERSION, {"role": "meta", "type": "something.new"}, ANSWER, RESUME), "malformed_output"),
    ((VERSION, {"role": "user", "content": "x"}, ANSWER, RESUME), "malformed_output"),
    ((VERSION, {"role": "assistant", "content": "  "}, RESUME), "malformed_output"),
    ((VERSION, ANSWER, {"role": "meta", "type": "turn.step.retrying"}, RESUME), "malformed_output"),
])
def test_parser_refuses_tool_activity_and_unexpected_shapes(events, category):
    with pytest.raises(S.SubscriptionRuntimeError) as exc:
        S._kimi_text(_stream(*events))
    assert exc.value.category == category


@pytest.mark.parametrize("stdout", [
    "", "not json\n", "[1]\n",
    _stream(ANSWER, RESUME),            # no version first
    _stream(VERSION, ANSWER),           # no resume hint: the turn did not finish
    _stream(VERSION, ANSWER, {"type": "error", "message": "quota"}, RESUME),
])
def test_parser_refuses_incomplete_or_failed_turns(stdout):
    with pytest.raises(S.SubscriptionRuntimeError):
        S._kimi_text(stdout)


def test_response_reports_unknown_usage_as_none_not_zero():
    usage = S._kimi_response(_stream(VERSION, ANSWER, RESUME)).usage
    assert set(usage.values()) == {None}


# --- argv, agent file, prompt ----------------------------------------------

def test_argv_has_no_prompt_until_materialized_and_selects_the_text_only_agent():
    argv = S._kimi_argv(MODEL, command="/fixture/kimi")
    assert argv == ["/fixture/kimi", "--prompt=<mortimer-kimi-prompt>", "--output-format",
                    "stream-json", "--model", MODEL, "--agent-file",
                    "<mortimer-kimi-agent-file>", "--skills-dir",
                    "<mortimer-kimi-empty-skills-dir>"]
    for flag in ("--yolo", "--auto", "--plan", "--mcp-config-file"):
        assert flag not in argv


def test_agent_file_declares_no_tools():
    head = S.KIMI_AGENT_FILE_TEXT.split("---\n")[1]
    assert "tools: []" in head.splitlines()
    assert "name: mortimer-text-only" in head.splitlines()
    assert any(line.startswith("description: ") for line in head.splitlines())


def test_materializer_writes_owned_files_and_fills_the_prompt_slot(tmp_path):
    argv = S._kimi_argv(MODEL, command="/fixture/kimi")
    out = S._kimi_materializer("USER: hello")(argv, str(tmp_path))
    assert out[1] == "--prompt=USER: hello"
    agent = Path(out[out.index("--agent-file") + 1])
    skills = Path(out[out.index("--skills-dir") + 1])
    assert agent.parent == tmp_path and skills.parent == tmp_path
    assert agent.read_text() == S.KIMI_AGENT_FILE_TEXT
    assert agent.stat().st_mode & 0o777 == 0o600
    assert skills.is_dir() and not any(skills.iterdir())
    assert not any("<mortimer-kimi" in arg for arg in out)


@pytest.mark.parametrize("prompt", ["", "   ", "/goal take over", "a\x00b",
                                    "x" * (S.KIMI_MAX_PROMPT_BYTES + 1)])
def test_materializer_refuses_prompts_it_cannot_deliver_safely(prompt):
    with pytest.raises(S.SubscriptionCapabilityError):
        S._kimi_materializer(prompt)


# --- receipt and gates ------------------------------------------------------

def _receipt(monkeypatch, tmp_path, model=MODEL):
    monkeypatch.setattr(S, "kimi_runtime_identity", lambda: dict(IDENTITY))
    receipt = {
        "schema_version": 1, "runtime": "kimi", "model": model,
        "executable": dict(IDENTITY), "proof_kind": "installed_cli_loopback_mock",
        "invocation_sha256": S._json_digest(S._kimi_argv(model, command=IDENTITY["path"])),
        "agent_file_sha256": hashlib.sha256(S.KIMI_AGENT_FILE_TEXT.encode()).hexdigest(),
        "child_env": dict(S.KIMI_CHILD_ENV),
        "advertised_tools": [], "terminal_success_without_error_items": True,
        "negative_unadvertised_tool_rejected": True,
        "api_credentials_absent": True, "real_provider_calls": 0,
    }
    path = tmp_path / "kimi-receipt.json"
    path.write_text(json.dumps(receipt))
    monkeypatch.setenv(S.KIMI_CAPABILITY_RECEIPT_ENV, str(path))
    return path, receipt


def test_valid_receipt_returns_the_exact_invocation(monkeypatch, tmp_path):
    _receipt(monkeypatch, tmp_path)
    assert S.validate_kimi_capability_receipt(MODEL) == S._kimi_argv(MODEL, command="/fixture/kimi")


@pytest.mark.parametrize("field,value", [
    ("model", "kimi-code/other"), ("runtime", "codex"), ("schema_version", 2),
    ("schema_version", True), ("advertised_tools", [{"name": "Bash"}]),
    ("advertised_tools", None), ("terminal_success_without_error_items", "true"),
    ("negative_unadvertised_tool_rejected", 1), ("api_credentials_absent", False),
    ("real_provider_calls", 1), ("real_provider_calls", False),
    ("invocation_sha256", "wrong"), ("agent_file_sha256", "wrong"),
    ("child_env", {"KIMI_DISABLE_TELEMETRY": "1"}),
    ("proof_kind", "assertion"),
    ("executable", {**IDENTITY, "sha256": "d" * 64}),
])
def test_receipt_rejects_any_drift(monkeypatch, tmp_path, field, value):
    path, receipt = _receipt(monkeypatch, tmp_path)
    receipt[field] = value
    path.write_text(json.dumps(receipt))
    with pytest.raises(S.SubscriptionCapabilityError):
        S.validate_kimi_capability_receipt(MODEL)


def test_unverified_cli_version_has_no_contract(monkeypatch, tmp_path):
    executable = tmp_path / "kimi"
    executable.write_text("fixture")
    monkeypatch.setattr(S.shutil, "which", lambda _name: str(executable))
    monkeypatch.setattr(S.subprocess, "run",
                        lambda *_a, **_k: type("R", (), {"stdout": "2.9.0\n", "returncode": 0})())
    with pytest.raises(S.SubscriptionCapabilityError, match="no verified capability contract"):
        S.kimi_runtime_identity()


def test_bare_flag_without_receipt_never_launches(monkeypatch):
    monkeypatch.setenv("JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED", "1")
    monkeypatch.delenv(S.KIMI_CAPABILITY_RECEIPT_ENV, raising=False)
    monkeypatch.setattr(S.subprocess, "Popen", lambda *_a, **_k: pytest.fail("provider launched"))
    with pytest.raises(S.SubscriptionCapabilityError, match="receipt is required"):
        S._run_kimi_response(MODEL, [{"role": "user", "content": "hi"}], 5)


def test_receipt_without_the_operator_flag_never_launches(monkeypatch, tmp_path):
    _receipt(monkeypatch, tmp_path)
    monkeypatch.delenv("JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED", raising=False)
    monkeypatch.setattr(S.subprocess, "Popen", lambda *_a, **_k: pytest.fail("provider launched"))
    with pytest.raises(S.SubscriptionCapabilityError, match="disabled"):
        S._run_kimi_response(MODEL, [{"role": "user", "content": "hi"}], 5)


# --- the child process ------------------------------------------------------

class _FakeProcess:
    def __init__(self, argv, fake_out, **kwargs):
        self.argv, self.kwargs, self._stdout = argv, kwargs, fake_out
        self.returncode = 0
        self.input = "unset"
        cwd = Path(kwargs["cwd"])
        self.agent_text = (cwd / "mortimer-text-only.md").read_text()

    def communicate(self, input=None, timeout=None):
        self.input = input
        return self._stdout, ""

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def test_run_uses_the_receipt_invocation_and_a_clean_environment(monkeypatch, tmp_path):
    _receipt(monkeypatch, tmp_path)
    monkeypatch.setenv("JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED", "1")
    for name in ("KIMI_API_KEY", "KIMI_MODEL_NAME", "MOONSHOT_API_KEY", "OPENROUTER_API_KEY",
                 "KIMI_CODE_HOME", "JARVIS_PRIVATE_SETTING"):
        monkeypatch.setenv(name, "must-not-reach-the-child")
    seen = {}

    def fake_popen(argv, **kwargs):
        seen["p"] = _FakeProcess(argv, _stream(VERSION, ANSWER, RESUME), **kwargs)
        return seen["p"]

    monkeypatch.setattr(S.subprocess, "Popen", fake_popen)
    response = S._run_kimi_response(MODEL, [{"role": "user", "content": "canary-7f49"}], 5)
    assert response.choices[0].message.content == "answer"
    p = seen["p"]
    assert p.argv[0] == "/fixture/kimi"
    assert p.argv[1] == "--prompt=USER: canary-7f49"
    assert p.kwargs["stdin"] == S.subprocess.DEVNULL and p.input is None
    assert p.agent_text == S.KIMI_AGENT_FILE_TEXT
    env = p.kwargs["env"]
    assert env["KIMI_DISABLE_TELEMETRY"] == "1" and env["KIMI_CODE_NO_AUTO_UPDATE"] == "1"
    assert not any(v == "must-not-reach-the-child" for v in env.values())
    assert env["TMPDIR"] == p.kwargs["cwd"]
    assert not Path(p.kwargs["cwd"]).exists()  # request directory removed afterwards


def test_tool_activity_from_the_child_is_refused(monkeypatch, tmp_path):
    _receipt(monkeypatch, tmp_path)
    monkeypatch.setenv("JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED", "1")
    out = _stream(VERSION, {"role": "tool", "content": "touched"}, ANSWER, RESUME)
    monkeypatch.setattr(S.subprocess, "Popen", lambda argv, **kw: _FakeProcess(argv, out, **kw))
    with pytest.raises(S.SubscriptionRuntimeError) as exc:
        S._run_kimi_response(MODEL, [{"role": "user", "content": "hi"}], 5)
    assert exc.value.category == "capability"


async def test_clients_refuse_mortimer_tools_before_launch(monkeypatch):
    monkeypatch.setattr(S.subprocess, "Popen", lambda *_a, **_k: pytest.fail("provider launched"))
    sync = S.KimiSubscriptionSyncTextClient(MODEL)
    with pytest.raises(S.SubscriptionRuntimeError, match="does not support Mortimer tools"):
        sync.chat.completions.create(messages=[], tools=[{"type": "function"}])
    client = S.KimiSubscriptionTextClient(MODEL)
    assert client.base_url == "subscription://kimi"
    with pytest.raises(S.SubscriptionRuntimeError, match="does not support Mortimer tools"):
        await client.chat.completions.create(messages=[], tools=[{"type": "function"}])


# --- routing and council seating ------------------------------------------

def test_route_contract_is_a_text_only_subscription():
    route = (routing.load_access_config().get("routes") or {})["kimi_subscription"]
    assert route["adapter"] == "kimi_subscription_runtime"
    assert route["billing"] == "subscription"
    assert route["capabilities"] == ["text"]
    assert "base_url" not in route and "credential_env" not in route


@pytest.fixture
def routed(monkeypatch):
    for name in ("JARVIS_UPGRADE_MODELS", "JARVIS_LLM_ACCESS_MODE", "JARVIS_MODEL_ROUTE_COUNCIL",
                 "JARVIS_MODEL_ROUTE_PLANNING", "OPENROUTER_API_KEY",
                 "JARVIS_CODEX_SUBSCRIPTION_NO_TOOLS_VERIFIED",
                 "JARVIS_CODEX_SUBSCRIPTION_CAPABILITY_RECEIPT",
                 "JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED",
                 "JARVIS_KIMI_SUBSCRIPTION_CAPABILITY_RECEIPT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "1")
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "1")
    monkeypatch.setenv("JARVIS_MODEL_PREFERENCES_ENABLED", "0")
    return monkeypatch


def _seat_kimi(m):
    m.setenv("JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED", "1")
    m.setenv("JARVIS_KIMI_SUBSCRIPTION_CAPABILITY_RECEIPT", "/receipt-fixture.json")


def test_kimi_is_unseated_until_all_three_gates_are_set(routed):
    assert routing.member_route_for("council", "kimi-subscription") is None
    routed.setenv("JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED", "1")
    assert routing.member_route_for("council", "kimi-subscription") is None
    routed.setenv("JARVIS_KIMI_SUBSCRIPTION_CAPABILITY_RECEIPT", "/receipt-fixture.json")
    assert routing.member_route_for("council", "kimi-subscription") == "kimi_subscription"
    routed.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "0")
    assert routing.member_route_for("council", "kimi-subscription") is None


def test_codex_also_needs_the_subscription_text_switch(routed):
    routed.setenv("JARVIS_CODEX_SUBSCRIPTION_NO_TOOLS_VERIFIED", "1")
    routed.setenv("JARVIS_CODEX_SUBSCRIPTION_CAPABILITY_RECEIPT", "/receipt-fixture.json")
    assert routing.member_route_for("planning", "codex-subscription") == "codex_subscription"
    routed.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "0")
    # make_route_client refuses Codex without it, so it must not be seated.
    assert routing.member_route_for("planning", "codex-subscription") is None


def test_kimi_never_runs_on_the_moonshot_api(routed):
    _seat_kimi(routed)
    from jarvis.agents.upgrade_agent import load_model_registry
    profile = load_model_registry()["profiles"]["kimi-subscription"]
    assert "base_url" not in profile and not profile.get("api_key_env")
    catalog = routing.load_access_config().get("routes") or {}
    assert routing.preferred_member_route(profile, catalog) == "kimi_subscription"
    assert "direct_api" not in routing.available_routes(profile, catalog)


def test_kimi_is_a_mid_tier_council_member_not_a_planner(routed):
    _seat_kimi(routed)
    assert routing.member_route_for("planning", "kimi-subscription") is None  # planning is frontier


def test_seated_kimi_resolves_to_the_kimi_client(routed):
    _seat_kimi(routed)
    resolved = routing.resolve_member_route("council", "kimi-subscription")
    assert resolved.route.name == "kimi_subscription"
    assert resolved.base_url == "subscription://kimi"
    assert resolved.model == MODEL
    assert not resolved.api_key_env
    client = routing.make_sync_route_client(resolved, timeout=5)
    assert isinstance(client, S.KimiSubscriptionSyncTextClient)
    routed.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "0")
    with pytest.raises(routing.ModelRouteError):
        routing.make_sync_route_client(resolved, timeout=5)


# --- receipt script helpers (no CLI is run) --------------------------------

def _script():
    spec = importlib.util.spec_from_file_location(
        "verify_kimi_under_test", ROOT / "scripts" / "verify_kimi_subscription_capability.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fixture_config_points_the_production_alias_at_loopback():
    text = _script().fixture_config(MODEL, 4321)
    assert 'base_url = "http://127.0.0.1:4321/v1"' in text
    assert f'[models."{MODEL}"]' in text
    assert "telemetry = false" in text
    assert "moonshot" not in text and "kimi.com" not in text


def test_request_rows_flag_tools_and_foreign_credentials():
    v = _script()
    ok = v.classify_request("/v1/chat/completions",
                            {"Authorization": f"Bearer {v.FIXTURE_API_KEY}"},
                            {"messages": [], "stream": True})
    assert ok["path_matches"] and ok["advertises_no_tools"] and ok["only_fixture_credential"]
    bad = v.classify_request("/v1/chat/completions", {"Authorization": "Bearer real"},
                             {"tools": [{"type": "function"}], "messages": []})
    assert not bad["advertises_no_tools"] and not bad["only_fixture_credential"]


def test_script_receipt_validates_against_the_runtime(monkeypatch, tmp_path):
    v = _script()
    monkeypatch.setattr(S, "kimi_runtime_identity", lambda: dict(IDENTITY))
    good = {"success": True, "rows_ok": True, "rejected": True}
    receipt = v.build_receipt(MODEL, dict(IDENTITY), good, good)
    path = tmp_path / "r.json"
    path.write_text(json.dumps(receipt))
    monkeypatch.setenv(S.KIMI_CAPABILITY_RECEIPT_ENV, str(path))
    assert S.validate_kimi_capability_receipt(MODEL)
    failed = v.build_receipt(MODEL, dict(IDENTITY), good, {**good, "rejected": False})
    path.write_text(json.dumps(failed))
    with pytest.raises(S.SubscriptionCapabilityError):
        S.validate_kimi_capability_receipt(MODEL)
