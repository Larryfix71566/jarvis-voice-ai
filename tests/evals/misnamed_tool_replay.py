"""Replay a bare tool name through the real, pinned Claude CLI (WS-40, 2026-12-27).

    python tests/evals/misnamed_tool_replay.py /path/to/claude

A scripted fake model on 127.0.0.1 writes ``delegate_task`` where the CLI
advertises ``mcp__mortimer__delegate_task``. The real CLI and the real native
session handle it. No account, inference, real tool or private data is used.
Exits 0 when every case ends as expected, for whole and streamed replies.
"""
from __future__ import annotations

import asyncio
import http.server
import json
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from jarvis import subscription_tools as T  # noqa: E402
from jarvis.model_execution import ModelExecutionRequest, ModelToolReference  # noqa: E402
from jarvis.privacy_policy import DataPolicy  # noqa: E402
from jarvis.subscription import SubscriptionCapabilityError  # noqa: E402

MODEL = "claude-opus-5-5"
SCHEMA = {"type": "object", "properties": {"request": {"type": "string"}},
          "required": ["request"], "additionalProperties": False}
MESSAGES = [{"role": "system", "content": "fixture"}, {"role": "user", "content": "fixture"}]


def _call(call_id, name):
    return {"type": "tool_use", "id": call_id, "name": name, "input": {"request": call_id}}


def _bare(call_id):
    return _call(call_id, "delegate_task")


def _good(call_id, name="delegate_task"):
    return _call(call_id, f"mcp__mortimer__{name}")


def _text(value):
    return {"type": "text", "text": value}


REFUSED = None
# name: (what the fake model writes in each round, tools Mortimer runs, final answer)
CASES = {
    "bare, then corrected": ([[_text("One moment."), _bare("a")], [_good("b")], [_text("Here it is.")]],
                             ["delegate_task"], "Here it is."),
    "bare beside a good call": ([[_bare("a"), _good("b", "system_status")], [_good("c")], [_text("Both.")]],
                                ["system_status", "delegate_task"], "Both."),
    "good call, then bare": ([[_good("a", "system_status"), _bare("b")], [_text("Done.")]],
                             ["system_status"], "Done."),
    "model gives up": ([[_bare("a")], [_text("I could not.")]], [], "I could not."),
    "third bare name": ([[_bare("a")], [_bare("b")], [_bare("c")], [_text("never")]], [], REFUSED),
    "unknown name": ([[_call("a", "Bash")], [_text("never")]], [], REFUSED),
}


def _sse(blocks, index, model):
    tools = any(block["type"] == "tool_use" for block in blocks)
    yield "message_start", {"message": {
        "id": f"msg_{index}", "type": "message", "role": "assistant", "model": model, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 8, "output_tokens": 0}}}
    for position, block in enumerate(blocks):
        if block["type"] == "tool_use":
            start, delta = {**block, "input": {}}, {
                "type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        else:
            start, delta = {**block, "text": ""}, {"type": "text_delta", "text": block["text"]}
        yield "content_block_start", {"index": position, "content_block": start}
        yield "content_block_delta", {"index": position, "delta": delta}
        yield "content_block_stop", {"index": position}
    yield "message_delta", {"delta": {"stop_reason": "tool_use" if tools else "end_turn",
                                      "stop_sequence": None}, "usage": {"output_tokens": 8}}
    yield "message_stop", {}


def _fake_model(rounds):
    remaining = iter(enumerate(rounds))

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            packet = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            index, blocks = next(remaining, (99, [_text("unexpected extra request")]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event, body in _sse(blocks, index, packet.get("model")):
                self.wfile.write(f"event: {event}\ndata: {json.dumps({'type': event, **body})}\n\n".encode())

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def _run(command, rounds, stream):
    server = _fake_model(rounds)
    ran: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mortimer-misnamed-", dir="/tmp") as home:
        class Session(T._ClaudeNativeSession):
            def _environment(self):
                return {**super()._environment(), "HOME": home, "CLAUDE_CONFIG_DIR": f"{home}/.claude",
                        "ANTHROPIC_API_KEY": "synthetic-not-a-key",
                        "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                        "CLAUDE_CODE_MAX_RETRIES": "0", "API_TIMEOUT_MS": "10000"}

        request = ModelExecutionRequest(
            "voice_supervisor", "task:0", "parent", "public fixture",
            tools=tuple(ModelToolReference(name, SCHEMA, name) for name in ("delegate_task", "system_status")),
            data_policy=DataPolicy("approved_external", "public-fixture"), timeout_s=30)
        session = Session(request, SimpleNamespace(model=MODEL), {"messages": MESSAGES}, command, stream=stream)
        messages = list(MESSAGES)
        try:
            async with asyncio.timeout(40):
                await session.start()
                while True:
                    completion = await session.next_completion(request, {"messages": messages})
                    message = completion.choices[0].message
                    if not message.tool_calls:
                        return ran, message.content
                    messages = [*messages, session.published_assistant]
                    for call in message.tool_calls:
                        ran.append(call.function.name)
                        messages.append({"role": "tool", "tool_call_id": call.id,
                                         "name": call.function.name, "content": "synthetic result"})
        except SubscriptionCapabilityError:
            return ran, REFUSED
        finally:
            await session.close()
            server.shutdown()
            server.server_close()


async def _main(command):
    failed = 0
    for stream in (False, True):
        for name, (rounds, tools, answer) in CASES.items():
            ran, got = await _run(command, rounds, stream)
            passed = ran == tools and got == answer
            failed += not passed
            print(f"{'PASS' if passed else 'FAIL'} stream={stream} {name}: ran={ran} answer={got!r}")
    return failed


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    version = subprocess.run([sys.argv[1], "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    print(version, "(verified contract)" if version in T.CLAUDE_NATIVE_VERSIONS else "(NOT a verified version)")
    raise SystemExit(1 if asyncio.run(_main(sys.argv[1])) else 0)
