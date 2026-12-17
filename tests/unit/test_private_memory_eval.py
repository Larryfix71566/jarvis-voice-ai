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


def test_failed_ip_restriction_aborts_and_reaps(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNTHETIC_KEY", "canary")
    process = Mock()
    process.poll.return_value = process.returncode = 71
    popen = Mock()
    popen.return_value = manager = Mock()
    manager.__enter__ = Mock(return_value=process)
    manager.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(evaluation.Refusal, match="ip_guard"):
        runner.trial(Path("runner"), Path("model"), tmp_path)
    command = popen.call_args.args[0]
    assert command[0] == "/usr/bin/sandbox-exec"
    assert "--offline" in command and "(deny network*)" in command[2]
    assert "canary" not in str(popen.call_args)
    assert set(popen.call_args.kwargs["env"]) == {"PATH", "HOME", "TMPDIR"}
    process.wait.assert_called_once()
