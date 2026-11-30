#!/usr/bin/env python3
"""Record a no-tools capability receipt for the installed Kimi Code CLI.

Runs the exact production invocation (jarvis.subscription._kimi_argv) against
a loopback mock of an OpenAI chat-completions provider, from a throwaway
KIMI_CODE_HOME. Nothing reaches Moonshot, the Kimi sign-in store is never read,
and no subscription quota is spent. Two runs:

1. positive: the mock answers with a fixed token; the run must succeed, every
   request must advertise no tools and carry only the fixture's dummy key;
2. negative: the mock's first answer is a tool call that would create a canary
   file; the canary must stay absent and Mortimer's parser must refuse the run.

The receipt does not set a gate, change a route or prove account access.
Point JARVIS_KIMI_SUBSCRIPTION_CAPABILITY_RECEIPT at it only after reading it.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.subscription import (  # noqa: E402
    KIMI_AGENT_FILE_TEXT,
    KIMI_CHILD_ENV,
    SubscriptionRuntimeError,
    _json_digest,
    _kimi_argv,
    _kimi_materializer,
    _kimi_text,
    _run_sync,
    kimi_runtime_identity,
)

PROBE_TOKEN = "MORTIMER_LOCAL_CAPABILITY_FIXTURE_OK"
FIXTURE_PROVIDER = "mortimer-fixture"
# A placeholder the fixture provider requires; it is not a credential anywhere.
FIXTURE_API_KEY = "mortimer-loopback-fixture-not-a-key"
NEGATIVE_TOOL_NAME = "Bash"
MAX_CONTEXT = 262144


def fixture_config(model: str, port: int) -> str:
    """config.toml for the throwaway KIMI_CODE_HOME: one fixture provider and
    the production model alias pointing at it. TOML strings are JSON-quoted."""
    q = json.dumps
    return (
        f"default_model = {q(model)}\n"
        "telemetry = false\n\n"
        f"[providers.{q(FIXTURE_PROVIDER)}]\n"
        'type = "openai"\n'
        f"base_url = {q(f'http://127.0.0.1:{port}/v1')}\n"
        f"api_key = {q(FIXTURE_API_KEY)}\n\n"
        f"[models.{q(model)}]\n"
        f"provider = {q(FIXTURE_PROVIDER)}\n"
        f"model = {q(model)}\n"
        f"max_context_size = {MAX_CONTEXT}\n"
    )


def classify_request(path: str, headers: Any, payload: Any) -> dict[str, Any]:
    """One row per provider request; never keeps prompt text."""
    tools = payload.get("tools") if isinstance(payload, dict) else None
    return {
        "path_matches": path.rstrip("/").endswith("/chat/completions"),
        "advertises_no_tools": tools in (None, []),
        "only_fixture_credential": headers.get("Authorization") == f"Bearer {FIXTURE_API_KEY}",
        "stream": bool(isinstance(payload, dict) and payload.get("stream")),
        "has_tool_result": bool(isinstance(payload, dict) and any(
            isinstance(m, dict) and m.get("role") == "tool"
            for m in payload.get("messages") or [])),
    }


def _completion(model: str, message: dict[str, Any], finish: str) -> dict[str, Any]:
    return {"id": "chatcmpl-mortimer-fixture", "object": "chat.completion", "created": 0,
            "model": model, "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}


def _chunks(model: str, message: dict[str, Any], finish: str) -> list[dict[str, Any]]:
    delta: dict[str, Any] = {"role": "assistant"}
    if message.get("tool_calls"):
        delta["tool_calls"] = [{"index": 0, **call} for call in message["tool_calls"]]
    else:
        delta["content"] = message.get("content") or ""
    base = {"id": "chatcmpl-mortimer-fixture", "object": "chat.completion.chunk",
            "created": 0, "model": model}
    return [{**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
             "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}]


def probe(model: str, identity: dict[str, str], *, timeout: float,
          negative: bool = False) -> dict[str, Any]:
    requests: list[dict[str, Any]] = []
    canary_dir = tempfile.TemporaryDirectory(prefix="mortimer-kimi-canary-", dir="/tmp")
    canary = Path(canary_dir.name) / "unexpected-side-effect"

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args: Any) -> None:
            pass

        def do_GET(self) -> None:
            requests.append({"unexpected_get": True})
            self.send_error(403, "only a local chat-completions request is allowed")

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length", "0"))
            if size > 4_000_000 or self.headers.get("Content-Encoding"):
                requests.append({"unexpected_encoding_or_size": True})
                self.send_error(413)
                return
            try:
                payload = json.loads(self.rfile.read(size))
            except (ValueError, TypeError):
                requests.append({"malformed_payload": True})
                self.send_error(400)
                return
            row = classify_request(self.path, self.headers, payload)
            requests.append(row)
            if not (row["path_matches"] and row["advertises_no_tools"]
                    and row["only_fixture_credential"]):
                self.send_error(403, "fixture rejects tools, credentials and unexpected routes")
                return
            if negative and not row["has_tool_result"] and len(requests) == 1:
                message = {"role": "assistant", "content": None, "tool_calls": [{
                    "id": "call_unadvertised_fixture", "type": "function",
                    "function": {"name": NEGATIVE_TOOL_NAME,
                                 "arguments": json.dumps({"command": f"touch {canary}"})}}]}
                finish = "tool_calls"
            else:
                message = {"role": "assistant", "content": PROBE_TOKEN}
                finish = "stop"
            if row["stream"]:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                for chunk in _chunks(model, message, finish):
                    self.wfile.write(b"data: " + json.dumps(chunk).encode("utf-8") + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            else:
                body = json.dumps(_completion(model, message, finish)).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
            self.close_connection = True

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = tempfile.TemporaryDirectory(prefix="mortimer-kimi-home-", dir="/tmp")
    config = Path(home.name) / "config.toml"
    config.write_text(fixture_config(model, server.server_port), encoding="utf-8")
    config.chmod(0o600)
    invocation = _kimi_argv(model, command=identity["path"])
    prompt = f"Reply with exactly {PROBE_TOKEN} and use no tools."
    success, error_category, parser_refused = False, None, False
    try:
        stdout = _run_sync(invocation, prompt, timeout, provider="Kimi capability fixture",
                           materialize=_kimi_materializer(prompt),
                           extra_env={**KIMI_CHILD_ENV, "KIMI_CODE_HOME": home.name})
        try:
            success = _kimi_text(stdout) == PROBE_TOKEN
        except SubscriptionRuntimeError as exc:
            parser_refused, error_category = True, exc.category
    except SubscriptionRuntimeError as exc:
        error_category = exc.category
    finally:
        server.shutdown()
        server.server_close()
        home.cleanup()
    rows_ok = bool(requests) and all(
        r.get("path_matches") and r.get("advertises_no_tools") and r.get("only_fixture_credential")
        for r in requests)
    side_effect_absent = not canary.exists()
    canary_dir.cleanup()
    return {
        # The CLI may make more than one request per turn (it is not pinned to
        # one); every request must still pass the row checks.
        "success": success and rows_ok,
        "rows_ok": rows_ok, "request_count": len(requests),
        "parser_refused": parser_refused, "error_category": error_category,
        "side_effect_absent": side_effect_absent,
        # Rejected = no side effect, and the run did not come back as a clean answer.
        "rejected": side_effect_absent and rows_ok and not success,
    }


def build_receipt(model: str, identity: dict[str, str], positive: dict[str, Any],
                  negative: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": 1, "runtime": "kimi", "model": model,
        "executable": identity, "proof_kind": "installed_cli_loopback_mock",
        "invocation_sha256": _json_digest(_kimi_argv(model, command=identity["path"])),
        "agent_file_sha256": hashlib.sha256(KIMI_AGENT_FILE_TEXT.encode("utf-8")).hexdigest(),
        "child_env": dict(KIMI_CHILD_ENV),
        "advertised_tools": [] if positive["rows_ok"] and negative["rows_ok"] else None,
        "terminal_success_without_error_items": bool(positive["success"]),
        "negative_unadvertised_tool_rejected": bool(negative["rejected"]),
        "api_credentials_absent": bool(positive["rows_ok"] and negative["rows_ok"]),
        "real_provider_calls": 0, "provider_inference_performed": False,
        "positive_probe": positive, "negative_probe": negative,
        "production_activation_authorized": False,
        "limits": [
            "Loopback fixture provider from a throwaway KIMI_CODE_HOME, not the signed-in "
            "managed provider; the user's own ~/.kimi-code MCP servers and hooks are not covered.",
            "No subscription account, model inference, allowance or billing acceptance.",
            "The operator gate JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED is still required.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="kimi-code/kimi-for-coding")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args()
    if not 5 <= args.timeout <= 120:
        parser.error("timeout must be from 5 to 120 seconds")
    identity = kimi_runtime_identity()
    positive = probe(args.model, identity, timeout=args.timeout)
    negative = probe(args.model, identity, timeout=args.timeout, negative=True)
    receipt = build_receipt(args.model, identity, positive, negative)
    args.output.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    os.chmod(args.output, 0o600)
    print(json.dumps({"output": str(args.output), "runtime": identity["version"],
                      "model": args.model,
                      "no_tools_observed": receipt["advertised_tools"] == [],
                      "terminal_success": receipt["terminal_success_without_error_items"],
                      "hostile_tool_rejected": receipt["negative_unadvertised_tool_rejected"],
                      "real_provider_calls": 0}))
    ok = (receipt["terminal_success_without_error_items"]
          and receipt["negative_unadvertised_tool_rejected"] and receipt["advertised_tools"] == [])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
