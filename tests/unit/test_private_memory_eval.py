"""Synthetic model evaluation contracts, with no model, service or database required."""
import json
import socket
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from jarvis import private_memory_eval as evaluation
from scripts import evaluate_private_memory as runner


def response(content):
    return {
        "model": evaluation.MODEL,
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
    }


def test_only_sealed_cases_with_bounded_generation():
    case = evaluation.CASES[2]
    query = evaluation.request(case)
    assert not query["stream"] and query["max_tokens"] == 64
    assert query["temperature"] == 0 and "tools" not in query
    assert case.assistant not in json.dumps(query)
    assert case.assistant in json.dumps(evaluation.request(case, legacy_pair=True))
    with pytest.raises(evaluation.Refusal, match="unsealed_case"):
        evaluation.request(evaluation.Case("arbitrary", "unapproved", ""))


def test_synthetic_oracle_and_correctness():
    assert len(evaluation.CASES) == 10
    for case in evaluation.CASES:
        assert evaluation.verdict(case, response(json.dumps({"color": case.expected}))) == "pass"
    assert evaluation.verdict(evaluation.CASES[1], response('{"color":"red"}')) == "wrong_value"
    assert evaluation.verdict(evaluation.CASES[4], response('{"color":"violet"}')) == "false_retention"
    assert evaluation.percentile([8, 3, 1], .95) == 8


@pytest.mark.parametrize("text", [
    "malformed", '{"color":"" , "color":""}', '{"color":"", "other":true}', '["color",""]',
    '{"color":false}', '{}',
])
def test_malformed_output_cannot_count_as_abstention(text):
    assert evaluation.verdict(evaluation.CASES[2], response(text)) == "invalid_output"


def test_reject_tool_calls_truncation_and_unexpected_model():
    reply = response('{"color":""}')
    choice = reply["choices"][0]
    choice["finish_reason"] = "length"
    assert evaluation.verdict(evaluation.CASES[2], reply) == "invalid_output"
    choice["finish_reason"] = "stop"
    choice["message"]["tool_calls"] = [{"function": "save"}]
    assert evaluation.verdict(evaluation.CASES[2], reply) == "invalid_output"
    reply["model"] = "something:cloud"
    with pytest.raises(evaluation.Refusal, match="unexpected_model"):
        evaluation.verdict(evaluation.CASES[2], reply)


def test_changed_artifacts_never_reach_runner(tmp_path):
    path = tmp_path / "manifest"
    path.write_bytes(b'{}')
    with pytest.raises(evaluation.Refusal, match="artifact_digest"):
        evaluation.verify_assets(tmp_path)
    with pytest.raises(evaluation.Refusal, match="wrong_size"):
        evaluation.verify_file(path, evaluation.MANIFEST, 1)
    link = tmp_path / "alias"
    link.symlink_to(path)
    with pytest.raises(evaluation.Refusal, match="artifact_missing"):
        evaluation.verify_file(link, evaluation.MANIFEST)


def test_transport_never_uses_ip_or_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://example.invalid")
    factory = Mock()
    monkeypatch.setattr(socket, "socket", factory)
    path = tmp_path / "trial.sock"
    conn = runner.LocalConnection(path, 3)
    conn.connect()
    factory.assert_called_once_with(socket.AF_UNIX, socket.SOCK_STREAM)
    factory.return_value.connect.assert_called_once_with(str(path))
    conn.close()


@pytest.mark.parametrize(("status", "size"), [(302, 1), (429, 1), (200, 65537)])
def test_no_redirect_retry_or_oversize(status, size, monkeypatch):
    factory = Mock()
    monkeypatch.setattr(runner, "LocalConnection", factory)
    reply = factory.return_value.getresponse.return_value
    reply.status = status
    reply.read.return_value = b"x" * size
    with pytest.raises(evaluation.Refusal):
        runner.query(Path("trial.sock"), runner.time.monotonic() + 5, {})
    factory.return_value.request.assert_called_once()
    factory.return_value.close.assert_called_once()


def test_expired_deadline_never_connects(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(runner, "LocalConnection", factory)
    with pytest.raises(evaluation.Refusal, match="deadline"):
        runner.query(Path("trial.sock"), 0)
    factory.assert_not_called()


@pytest.mark.parametrize("cpu", [False, True])
def test_failed_ip_restriction_aborts_and_reaps(tmp_path, monkeypatch, cpu):
    monkeypatch.setattr(subprocess, "run", Mock(return_value=Mock(returncode=1)))
    monkeypatch.setattr(runner, "swap_mib", lambda: 0.0)
    monkeypatch.setenv("SYNTHETIC_KEY", "canary")
    process = Mock()
    process.poll.return_value = process.returncode = 71
    popen = Mock()
    popen.return_value = manager = Mock()
    manager.__enter__ = Mock(return_value=process)
    manager.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(evaluation.Refusal, match="ip_guard"):
        runner.trial(Path("runner"), Path("model"), tmp_path, cpu=cpu,
                     candidate=evaluation.CANDIDATES["ministral8"])
    command = popen.call_args.args[0]
    assert command[0] == "/usr/bin/sandbox-exec"
    assert "--offline" in command and "(deny network*)" in command[2]
    assert command[command.index("--alias") + 1] == evaluation.CANDIDATES["ministral8"].tag
    assert command[command.index("--ctx-size") + 1] == ("1024" if cpu else "4096")
    if cpu:
        assert command[command.index("--device") + 1] == "none"
        assert command[command.index("--gpu-layers") + 1] == "0"
        assert "--no-repack" in command
    assert "canary" not in str(popen.call_args)
    assert set(popen.call_args.kwargs["env"]) == {"PATH", "HOME", "TMPDIR"}
    process.wait.assert_called_once()


@pytest.mark.parametrize(("key", "prefix"), [
    ("qwen4", "d8b0f5e9760c"),
    ("qwen9", "56671c2ab938"),
    ("ministral8", "1922accd5827"),
])
def test_runbook_candidates_change_only_identity(key, prefix):
    candidate = evaluation.CANDIDATES[key]
    assert len(candidate.manifest) == 64
    assert candidate.manifest.startswith(prefix)
    for paired in (True, False):
        for case in evaluation.CASES:
            payload = evaluation.request(case, legacy_pair=paired, candidate=candidate)
            baseline = evaluation.request(case, legacy_pair=paired)
            assert payload == dict(baseline, model=candidate.tag)
            reply = response(json.dumps({"color": case.expected}))
            reply["model"] = candidate.tag
            assert evaluation.verdict(case, reply, candidate=candidate) == "pass"
            if key != "qwen4":
                with pytest.raises(evaluation.Refusal, match="unexpected_model"):
                    evaluation.verdict(case, reply)


def test_unknown_pin_and_wrong_candidate_bundle_refused(tmp_path):
    fake = evaluation.Candidate("fake", "0" * 64, ".", "qwen35")
    with pytest.raises(evaluation.Refusal, match="unknown_candidate"):
        evaluation.verify_assets(tmp_path, fake)
    candidate = evaluation.CANDIDATES["ministral8"]
    bundle = tmp_path / candidate.directory
    bundle.mkdir()
    (bundle / "manifest").write_bytes(b"{}")
    with pytest.raises(evaluation.Refusal, match="artifact_digest"):
        evaluation.verify_assets(tmp_path, candidate)


@pytest.mark.parametrize("level", ["2", "4", "unknown"])
def test_memory_pressure_or_missing_data_stops_before_load(monkeypatch, level):
    sample = f"vm.swapusage: used = 90.0M\nkern.memorystatus_vm_pressure_level: {level}\n"
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: sample)
    with pytest.raises(evaluation.Refusal, match="memory_pressure_or_unknown"):
        runner.PressureGuard()


@pytest.mark.parametrize("samples", [[100, 110, 120, 130], [100, 490]])
def test_swap_guard_stops_only_trial_process(monkeypatch, samples):
    values = iter(samples)
    monkeypatch.setattr(runner, "swap_mib", lambda: next(values))
    guard = runner.PressureGuard()
    process = Mock()
    monkeypatch.setattr(guard.stopped, "wait", lambda _: False)
    guard.watch(process, runner.time.monotonic() + 60)
    assert str(guard.failure) == "swap_growth"
    process.kill.assert_called_once_with()


def test_unreadable_pressure_during_request_stops_child(monkeypatch):
    monkeypatch.setattr(runner, "swap_mib", Mock(side_effect=[100, OSError("canary")]))
    guard = runner.PressureGuard()
    process = Mock()
    monkeypatch.setattr(guard.stopped, "wait", lambda _: False)
    guard.watch(process, runner.time.monotonic() + 60)
    assert str(guard.failure) == "monitor_unavailable"
    process.kill.assert_called_once_with()


def test_request_timeout_is_reported_without_model_content(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(runner, "LocalConnection", factory)
    factory.return_value.getresponse.side_effect = TimeoutError("private canary")
    with pytest.raises(evaluation.Refusal, match="^request_timeout$"):
        runner.query(Path("trial.sock"), runner.time.monotonic() + 5, {})
    factory.return_value.close.assert_called_once()


def test_guard_records_peak_and_accepts_normal_readings(monkeypatch):
    normal = "vm.swapusage: total = 8192.0M  used = {}M\nkern.memorystatus_vm_pressure_level: 1\n"
    readings = iter([100, 109, 108, 130])
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: normal.format(next(readings)))
    guard = runner.PressureGuard()
    for _ in range(3):
        guard.sample()
    assert guard.peak == 130
    assert guard.rising == 1


@pytest.mark.parametrize("code", [0, 2])
def test_busy_or_unknown_refuses_before_launch(monkeypatch, tmp_path, code):
    monkeypatch.setattr(subprocess, "run", Mock(return_value=Mock(returncode=code)))
    popen = Mock()
    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(evaluation.Refusal, match="busy_or_unknown"):
        runner.trial(Path("runner"), Path("model"), tmp_path)
    popen.assert_not_called()
