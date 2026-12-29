"""Native subscription tool sessions suspended at Mortimer's own tool loop.

Claude receives only the request's explicit MCP schemas. The gateway is a
transport, never a skill executor: pending calls become normal completion tool
calls, and only a later policy-checked Mortimer request supplies their results.
The feature and exact-version native acceptance receipt are both mandatory.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.subscription import (
    SubscriptionCapabilityError,
    SubscriptionRuntimeError,
    _file_digest,
    _json_digest,
    _prompt,
    _subscription_env,
    _terminate_async,
    normalize_claude_usage,
    provider_command,
)
from jarvis.privacy_policy import tool_argument_limit, tool_result_limit, bounded_tool_arguments

TOOLS_ENABLED_ENV = "JARVIS_SUBSCRIPTION_TOOLS_ENABLED"
TOOL_CAPABILITY_RECEIPT_ENV = "JARVIS_SUBSCRIPTION_TOOL_CAPABILITY_RECEIPT"
PROTOCOL = "claude-stream-json-mortimer-mcp-v2"
# Both exact versions passed installed-binary localhost control/tool isolation
# fixtures. This identity gate never replaces exact workload/model/schema proof.
# 2.1.291 evidence: docs/acceptance/command-console/receipts/ws17-claude-291-native-contract-2026-10-21.json
CLAUDE_NATIVE_VERSIONS = frozenset({"2.1.290 (Claude Code)", "2.1.291 (Claude Code)"})
MAX_TOOL_CALLS = 32
# 2026-12-27 (WS-40): bare tool names tolerated per native session; see
# _ClaudeNativeSession._misnamed_condition.
MAX_MISNAMED_CALLS = 2
MAX_RESULT_CHARACTERS = 1_000_000  # Same content limit as ModelContextMessage.
MAX_RESULT_FRAME_BYTES = 6 * MAX_RESULT_CHARACTERS + 128
MAX_NATIVE_FRAME_BYTES = MAX_RESULT_FRAME_BYTES + 65_536
_GATEWAY_NAME = "mortimer"
_POST_TOOL_CALLBACK = "mortimer_post_tool_v1"
# Matches the native wire framing in official claude-agent-sdk 0.2.163's
# _internal/query.py. The installed 2.1.290 CLI was independently probed.
NATIVE_CONTROL_CONTRACT = {
    "subtype": "initialize", "skills": [],
    "hooks": {"PostToolUse": [{"matcher": None,
                                "hookCallbackIds": [_POST_TOOL_CALLBACK], "timeout": 120}]},
}
NATIVE_ISOLATION_ENV = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                        "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
                        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
NATIVE_PROTOCOL_SOURCE = {"package": "claude-agent-sdk", "version": "0.2.163",
                          "file": "claude_agent_sdk/_internal/query.py",
                          "sha256": "0562517de949f4431177f204fe84cda3265f495d0eb0a949b9ced96cc5bd8276"}

# 2026-11-23 (WS-43): voice-only opt-ins, all OFF by default. Streaming turns on
# --include-partial-messages text deltas AND the pre-started spare session;
# the pre-start alone can be turned off; the effort level is independent.
VOICE_STREAMING_ENV = "JARVIS_VOICE_STREAMING_ENABLED"
VOICE_PRESTART_ENV = "JARVIS_VOICE_PRESTART_ENABLED"
VOICE_EFFORT_ENV = "JARVIS_VOICE_EFFORT"
VOICE_EFFORTS = ("low", "medium", "high")


def voice_streaming_enabled(environ: Any = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(VOICE_STREAMING_ENV) == "1"


def voice_prestart_enabled(environ: Any = None) -> bool:
    env = os.environ if environ is None else environ
    return voice_streaming_enabled(env) and env.get(VOICE_PRESTART_ENV) != "0"


def voice_effort(environ: Any = None) -> str | None:
    """None when unset or empty; any value outside VOICE_EFFORTS is refused."""
    env = os.environ if environ is None else environ
    value = env.get(VOICE_EFFORT_ENV)
    if not value:
        return None
    if value not in VOICE_EFFORTS:
        raise ValueError("voice effort must be low, medium or high")
    return value


def _encode_frame(packet: dict[str, Any], limit: int) -> bytes:
    try:
        frame = (json.dumps(packet, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise SubscriptionCapabilityError("native transport content cannot be encoded") from exc
    if len(frame) > limit:
        raise SubscriptionCapabilityError("native transport frame exceeds its byte limit")
    return frame


def _result_frame(content: str, name: str | None = None) -> bytes:
    quota = tool_result_limit(name)
    if not isinstance(content, str) or len(content) > quota:
        raise SubscriptionCapabilityError("native tool result exceeds the execution content limit")
    return _encode_frame({"ok": True, "content": content}, 6 * quota + 128)


def _request_frame_limit(names):
    return max(262144, max((tool_argument_limit(name) for name in names), default=16384) + 65536)


def _native_frame_limit(names):
    return max(MAX_NATIVE_FRAME_BYTES,
               max((6 * tool_result_limit(name) + 128 for name in names), default=0) + 65536)


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    try:
        writer.close()
        await writer.wait_closed()
    except (ConnectionError, OSError):
        pass  # The failure is recorded by its owner; no private transport error escapes.


def _claude_tool_argv(command: str, model: str, mcp_path: str,
                      system_path: str, names: list[str], *, stream: bool = False,
                      effort: str | None = None) -> list[str]:
    argv = [command, "--print", "--input-format", "stream-json", "--output-format",
            "stream-json", "--verbose", "--no-session-persistence", "--restricted",
            "--setting-sources", "", "--disable-slash-commands", "--no-chrome",
            "--strict-mcp-config", "--mcp-config", mcp_path, "--tools", "",
            "--allowed-tools", ",".join(f"mcp__{_GATEWAY_NAME}__{name}" for name in names),
            "--permission-mode", "dontAsk", "--permission-prompts", "none",
            "--system-prompt-file", system_path, "--model", model]
    # 2026-11-23 (WS-43): appended only when requested, so the default argv (and
    # its receipt digest) is unchanged.
    if stream:
        argv.append("--include-partial-messages")
    if effort:
        argv += ["--effort", effort]
    return argv


def claude_tool_runtime_identity() -> dict[str, str]:
    selected = shutil.which(provider_command("claude"))
    if not selected:
        raise SubscriptionCapabilityError("Claude native tool runtime is unavailable")
    path = Path(selected).resolve()
    try:
        with tempfile.TemporaryDirectory(prefix="mortimer-runtime-", dir="/tmp") as cwd:
            result = subprocess.run([str(path), "--version"], cwd=cwd,
                                    env=_subscription_env(cwd), capture_output=True,
                                    text=True, timeout=5, check=False)
        version = result.stdout.strip()
        if result.returncode != 0 or version not in CLAUDE_NATIVE_VERSIONS:
            raise SubscriptionCapabilityError("Claude native tool version has no verified contract")
        return {"path": str(path), "version": version, "sha256": _file_digest(path)}
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SubscriptionCapabilityError("Claude native tool identity could not be checked") from exc


# 2026-12-27 (WS-40, closure plan 10.9 package 1): the last identity that
# passed, with the file state it was read from. Checking it starts
# `claude --version` and hashes the binary, which ran on every voice turn.
_identity_cache: tuple[tuple, dict[str, str]] | None = None


def _runtime_file_state() -> tuple | None:
    """The resolved CLI and what changes when its file does; None if unreadable."""
    selected = shutil.which(provider_command("claude"))
    if not selected:
        return None
    try:
        path = Path(selected).resolve()
        info = path.stat()
    except OSError:
        return None
    # The change time catches a rewrite that restores the modification time.
    return (str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _request_runtime_identity() -> dict[str, str]:
    """claude_tool_runtime_identity, checked again only when the file changes.

    For request validation only: the receipt scripts call the check itself, so
    their before-and-after comparisons always read the binary.
    """
    global _identity_cache
    state = _runtime_file_state()
    cached = _identity_cache
    if state is not None and cached is not None and cached[0] == state:
        return dict(cached[1])
    identity = claude_tool_runtime_identity()  # A refusal raises, so it is never kept.
    # A file replaced during the check no longer has this state, so it is checked
    # again; a link moved during it could move back, so the paths must agree.
    if state is not None and identity["path"] == state[0]:
        _identity_cache = (state, dict(identity))
    return identity


_logger = logging.getLogger(__name__)

# 2026-11-23 (WS-40): every native tool request needs a receipt for its EXACT
# model and tool menu, and the menus depend on the live roster, kill switches
# and skills. Each new native session records its menu here (schemas only, no
# conversation) so scripts/verify_claude_tool_receipts.py can prove it.
TOOL_MENU_DIR_ENV = "JARVIS_TOOL_MENU_DIR"
DEFAULT_TOOL_MENU_DIR = "logs/tool-menus"
TOOL_MENU_KIND = "mortimer_tool_menu"


def tool_menu_record(workload: str, model: str, tools: Any, *, stream: bool = False,
                     effort: str | None = None) -> dict[str, Any]:
    record = {"record_kind": TOOL_MENU_KIND, "schema_version": 1, "workload": workload,
              "model": model, "tools": [{"name": tool.name, "description": tool.description,
                                         "parameters": dict(tool.parameters)} for tool in tools]}
    if stream:
        record["stream_text"] = True
    if effort:
        record["effort"] = effort
    return record


def tool_menu_path(directory: str | Path, record: dict[str, Any]) -> Path:
    """One file per workload, model and exact menu."""
    if "stream_text" in record or "effort" in record:
        # 2026-11-23 (WS-43): a streamed or effort-tagged menu is a different
        # argv, so it gets its own file and coexists with the buffered menu.
        key = _json_digest([record["model"], record["tools"], {
            "stream_text": bool(record.get("stream_text")), "effort": record.get("effort")}])[:12]
    else:
        key = _json_digest([record["model"], record["tools"]])[:12]
    workload = "".join(ch for ch in str(record["workload"]) if ch.isalnum() or ch in "_-") or "workload"
    return Path(directory) / f"{workload}-{key}.json"


def write_tool_menu(path: str | Path, record: dict[str, Any]) -> bool:
    """Atomically replace the menu file when it changed; owner-only."""
    target = Path(path)
    text = json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    try:
        if target.is_file() and target.read_text(encoding="utf-8") == text:
            return False
    except (OSError, UnicodeError):
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".tool-menu-", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return True


def record_tool_menu(workload: str, model: str, tools: Any, *, stream: bool = False,
                     effort: str | None = None) -> Path | None:
    """Best effort: a failure is logged and never blocks a request."""
    try:
        record = tool_menu_record(workload, model, tools, stream=stream, effort=effort)
        path = tool_menu_path(os.environ.get(TOOL_MENU_DIR_ENV) or DEFAULT_TOOL_MENU_DIR, record)
        if write_tool_menu(path, record):
            _logger.info("tool_menu_recorded workload=%s tools=%d path=%s",
                         workload, len(record["tools"]), path)
        return path
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        _logger.info("tool_menu_unrecorded workload=%s error=%s", workload, type(exc).__name__)
        return None


MAX_RECEIPT_BYTES = 500_000
# 2026-11-23 (WS-40): voice and every tool-using agent run in one process with
# different models and tool menus, and a receipt matches exactly one of them.
# The receipt variable may therefore name a folder; any receipt in it that
# matches this request's model, executable and exact menu is accepted.
MAX_RECEIPTS_IN_STORE = 128


def _receipt_matches(receipt: Any, identity: dict[str, str], model: str,
                     names: list[str], tools: Any, *, stream: bool = False,
                     effort: str | None = None) -> bool:
    invocation = _claude_tool_argv(identity["path"], model, "<mcp-config>", "<system-prompt>", names,
                                   stream=stream, effort=effort)
    return not (type(receipt) is not dict
            or type(receipt.get("schema_version")) is not int or receipt.get("schema_version") != 1
            or receipt.get("provider") != "claude"
            or receipt.get("model") != model or receipt.get("executable") != identity
            or receipt.get("protocol") != PROTOCOL
            or receipt.get("invocation_sha256") != _json_digest(invocation)
            or receipt.get("tool_names") != names
            or receipt.get("tool_schema_sha256") != _json_digest([
                {"name": tool.name, "description": tool.description,
                 "parameters": dict(tool.parameters)} for tool in tools])
            or receipt.get("native_tool_call_observed") is not True
            or receipt.get("unknown_tool_rejected") is not True
            or receipt.get("unadvertised_host_tool_rejected") is not True
            or receipt.get("unadvertised_host_tool_side_effect_absent") is not True
            or receipt.get("builtins_disabled") is not True
            or receipt.get("customization_canaries_absent") is not True
            or receipt.get("system_constraints_observed") is not True
            or receipt.get("control_protocol_sha256") != _json_digest(NATIVE_CONTROL_CONTRACT)
            or receipt.get("protocol_source") != NATIVE_PROTOCOL_SOURCE
            or receipt.get("isolation_env_sha256") != _json_digest(NATIVE_ISOLATION_ENV)
            or receipt.get("api_credentials_absent") is not True
            or receipt.get("terminal_success_without_error_items") is not True)


def _receipt_candidates(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    if not source.is_dir():
        raise ValueError("receipt unavailable")
    files = sorted(path for path in source.iterdir()
                   if path.suffix == ".json" and not path.name.startswith(".")
                   and path.is_file() and not path.is_symlink())
    if len(files) > MAX_RECEIPTS_IN_STORE:
        raise ValueError("receipt store too large")
    return files


def _validate_native_receipt(model: str, names: list[str], tools: Any = (), *,
                             stream: bool = False, effort: str | None = None) -> dict[str, str]:
    if os.environ.get(TOOLS_ENABLED_ENV) != "1":
        raise SubscriptionCapabilityError("subscription native tools are disabled")
    path = os.environ.get(TOOL_CAPABILITY_RECEIPT_ENV)
    if not path:
        raise SubscriptionCapabilityError("native tool capability acceptance receipt is required")
    try:
        candidates = _receipt_candidates(Path(path))
        identity = _request_runtime_identity()
        for candidate in candidates:
            if candidate.stat().st_size > MAX_RECEIPT_BYTES:
                continue
            try:
                receipt = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeError):
                continue
            if _receipt_matches(receipt, identity, model, names, tools, stream=stream, effort=effort):
                return identity
        raise ValueError("receipt mismatch")
    except SubscriptionCapabilityError:
        raise
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise SubscriptionCapabilityError("native tool acceptance does not match this request") from exc


@dataclass
class _Pending:
    call_id: str
    name: str
    arguments: dict[str, Any]
    result: asyncio.Future[str]
    task_id: str
    claimed: bool = False
    constraints: str = ""
    hook_done: bool = False
    frame: bytes | None = None
    delivery: asyncio.Future[bool] | None = None


@dataclass(frozen=True)
class _TextDelta:
    """A streamed fragment of the current round's spoken text (WS-43)."""
    text: str


class _ClaudeNativeSession:
    """One ephemeral provider process and private IPC channel per parent run."""

    def __init__(self, request: Any, resolved: Any, completion_args: dict[str, Any],
                 command: str, *, max_tool_calls: int = MAX_TOOL_CALLS,
                 stream: bool = False, effort: str | None = None):
        self.parent_id = request.parent_request_id
        self.workload = request.workload
        self.model = resolved.model
        self.task_id = request.task_id
        self.origin_task_id = request.task_id
        self.names = [tool.name for tool in request.tools]
        self.schemas = {tool.name: dict(tool.parameters) for tool in request.tools}
        self.descriptions = {tool.name: tool.description for tool in request.tools}
        self.command = command
        self.max_tool_calls = max_tool_calls
        self.call_count = 0
        self.pending: dict[str, _Pending] = {}
        self.completed: dict[str, _Pending] = {}
        self.seen_ids: set[str] = set()
        self.gateway_requests: set[str] = set()
        self.control_requests: set[str] = set()
        self.initialize_id = uuid.uuid4().hex
        self.initialized: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.messages = copy.deepcopy(completion_args["messages"])
        self.published_assistant: dict[str, Any] | None = None
        # Text blocks of the current native message, kept until its tool batch.
        self.text_message_id: Any = None
        self.message_text: list[str] = []
        # Calls staged from the assistant message still being read. The CLI
        # emits one event per content block, so the batch is published only
        # when that message ends (see _flush_batch), never after one block.
        self.unpublished: list[_Pending] = []
        self.batch_message_id: Any = None
        # 2026-12-22: the CLI starts a tool as soon as its block is complete,
        # while the model is still writing the next one. A later call of the
        # SAME assistant message therefore arrives while the first one runs.
        # It waits here and is published as its own batch once the host has
        # answered the published one; it is not a new, overlapping request.
        self.published_message_id: Any = None
        self.deferred: list[_Pending] = []
        self.queue: asyncio.Queue[Any] = asyncio.Queue()
        self.pending_ready = asyncio.Condition()
        self.closed = False
        self.failure: BaseException | None = None
        self.suspended = False
        self.temp = tempfile.TemporaryDirectory(prefix="mortimer-native-tools-", dir="/tmp")
        self.directory = Path(self.temp.name)
        self.nonce = secrets.token_hex(32)
        self.socket_path = self.directory / "gateway.sock"
        self.process: asyncio.subprocess.Process | None = None
        self.server: asyncio.AbstractServer | None = None
        self.readers: list[asyncio.Task[Any]] = []
        self.gateway_tasks: set[asyncio.Task[Any]] = set()
        self.start_time = time.monotonic()
        self.deadline = self.start_time + request.timeout_s
        # 2026-11-23 (WS-43): streamed text deltas, and the launch/bind split
        # that lets voice start the provider process before the user speaks.
        self.stream = stream
        self.effort = effort
        self.round_text: list[str] = []
        self.streaming_round = False
        # Calls the model wrote without the gateway prefix, by id, until the CLI
        # reports its own "no such tool" error for them.
        self.misnamed: set[str] = set()
        self.misnamed_count = 0
        self.bound = False
        self.launched_at: float | None = None
        self.system_written: str | None = None

    @staticmethod
    def system_text(messages: list[dict[str, Any]]) -> str:
        """Exactly what launch writes to system.txt, so a spare can be compared."""
        return "\n\n".join(message["content"] for message in messages
                            if message.get("role") == "system")

    @staticmethod
    def _refuse_tool_history(messages: list[dict[str, Any]]) -> None:
        if any(message.get("role") == "tool" or message.get("tool_calls") for message in messages):
            raise SubscriptionCapabilityError("a native session cannot start with unrelated tool history")

    async def launch(self) -> None:
        """Start the provider and finish initialization; the prompt is sent later."""
        self._refuse_tool_history(self.messages)
        self.server = await asyncio.start_unix_server(self._gateway, path=str(self.socket_path),
                                                     limit=_request_frame_limit(self.names))
        self.socket_path.chmod(0o600)
        config = {"socket": str(self.socket_path), "nonce": self.nonce,
                  "parent_id": self.parent_id, "task_id": self.task_id,
                  "tools": [{"name": name, "description": self.descriptions[name],
                             "inputSchema": self.schemas[name]} for name in self.names]}
        gateway_path = self.directory / "gateway.json"
        gateway_path.write_text(json.dumps(config), encoding="utf-8")
        gateway_path.chmod(0o600)
        mcp_path = self.directory / "mcp.json"
        mcp_path.write_text(json.dumps({"mcpServers": {_GATEWAY_NAME: {
            "command": sys.executable, "args": [str(Path(__file__).resolve()), "--gateway", str(gateway_path)]
        }}}), encoding="utf-8")
        mcp_path.chmod(0o600)
        system_path = self.directory / "system.txt"
        self.system_written = self.system_text(self.messages)
        system_path.write_text(self.system_written, encoding="utf-8")
        system_path.chmod(0o600)
        argv = _claude_tool_argv(self.command, self.model, str(mcp_path), str(system_path), self.names,
                                 **self._argv_options())
        self.process = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, cwd=self.temp.name,
            env=self._environment(), start_new_session=True,
            limit=_native_frame_limit(self.names),
        )
        self.readers = [asyncio.create_task(self._stdout()), asyncio.create_task(self._stderr())]
        await self._write_native({"type": "control_request", "request_id": self.initialize_id,
                                  "request": NATIVE_CONTROL_CONTRACT})
        async with asyncio.timeout(max(0.001, self.deadline - time.monotonic())):
            await self.initialized
        self.launched_at = time.monotonic()

    def _argv_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if self.stream:
            options["stream"] = True
        if self.effort:
            options["effort"] = self.effort
        return options

    async def send_prompt(self) -> None:
        ordinary = [message for message in self.messages if message.get("role") != "system"]
        prompt = _prompt(ordinary) if ordinary else "Follow the supplied instructions."
        self.bound = True
        await self._write_native({"type": "user", "client_composed": True,
                                  "message": {"role": "user", "content": prompt}})

    async def start(self) -> None:
        await self.launch()
        await self.send_prompt()

    def matches(self, request: Any, resolved: Any, completion_args: dict[str, Any],
                effort: str | None) -> str | None:
        """None when this pre-started session may serve ``request``, else a fixed reason."""
        if self.bound:
            return "bound"
        if self.closed:
            return "closed"
        if self.failure is not None:
            return "failed"
        if self.process is None or self.process.returncode is not None:
            return "process_exited"
        if (not self.initialized.done() or self.initialized.cancelled()
                or self.initialized.exception() is not None):
            return "not_initialized"
        if request.parent_request_id != self.parent_id:
            return "parent"
        if request.workload != self.workload:
            return "workload"
        if request.task_id != self.origin_task_id:
            return "task"
        if resolved.model != self.model:
            return "model"
        if bool(completion_args.get("stream")) != self.stream:
            return "stream"
        if effort != self.effort:
            return "effort"
        if (self.names != [tool.name for tool in request.tools]
                or self.schemas != {tool.name: dict(tool.parameters) for tool in request.tools}
                or self.descriptions != {tool.name: tool.description for tool in request.tools}):
            return "tools"
        try:
            if self.system_text(completion_args["messages"]) != self.system_written:
                return "system"
        except (KeyError, TypeError):
            return "system"
        return None

    async def bind(self, request: Any, completion_args: dict[str, Any]) -> None:
        """Hand a launched spare its real turn; the deadline starts at this write."""
        if self.bound or self.closed or self.launched_at is None:
            raise SubscriptionRuntimeError("native spare cannot be bound")
        self._refuse_tool_history(completion_args["messages"])
        self.messages = copy.deepcopy(completion_args["messages"])
        self.task_id = request.task_id
        self.start_time = time.monotonic()
        self.deadline = self.start_time + request.timeout_s
        await self.send_prompt()

    def _environment(self) -> dict[str, str]:
        env = _subscription_env(self.temp.name)
        env.update(NATIVE_ISOLATION_ENV)
        return env

    async def _write_native(self, packet: dict[str, Any]) -> None:
        if self.closed or not self.process or not self.process.stdin:
            raise SubscriptionRuntimeError("native control transport is unavailable")
        self.process.stdin.write(_encode_frame(packet, _native_frame_limit(self.names)))
        await self.process.stdin.drain()

    async def _post_tool_hook(self, event: dict[str, Any]) -> None:
        request_id = event.get("request_id")
        request = event.get("request", {})
        source = request.get("input", {})
        call_id = request.get("tool_use_id")
        pending = self.completed.get(call_id) if isinstance(call_id, str) else None
        if (not isinstance(request_id, str) or not request_id or request_id in self.control_requests
                or request.get("subtype") != "hook_callback"
                or request.get("callback_id") != _POST_TOOL_CALLBACK
                or not isinstance(source, dict) or source.get("hook_event_name") != "PostToolUse"
                or source.get("tool_use_id") != call_id or pending is None or pending.hook_done
                or source.get("tool_name") != f"mcp__{_GATEWAY_NAME}__{pending.name}"
                or source.get("tool_input") != pending.arguments or not pending.claimed
                or not pending.result.done() or pending.result.cancelled()):
            raise SubscriptionCapabilityError("native tool hook binding is invalid")
        if pending.delivery is not None and not await pending.delivery:
            raise SubscriptionRuntimeError("native tool result delivery failed", category="transport")
        self.control_requests.add(request_id)
        output: dict[str, Any] = {}
        if pending.constraints:
            # Official PostToolUse additionalContext is emitted as a native
            # role=system reminder after the result, preserving BaseAgent's
            # failure/draft constraints without rewriting tool content.
            output = {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                              "additionalContext": pending.constraints}}
        await self._write_native({"type": "control_response", "response": {
            "subtype": "success", "request_id": request_id, "response": output}})
        pending.hook_done = True

    def _continues_batch(self, event: dict[str, Any]) -> bool:
        """True while the staged batch's assistant message is still being read."""
        kind = event.get("type")
        if kind == "assistant":
            message = event.get("message")
            return (isinstance(message, dict) and isinstance(self.batch_message_id, str)
                    and message.get("id") == self.batch_message_id)
        if kind == "stream_event":
            inner = event.get("event")
            return (isinstance(inner, dict)
                    and inner.get("type") not in {"message_delta", "message_stop"})
        return False

    def _misnamed_condition(self, call_id: Any, staged: list[_Pending]) -> str | None:
        """First refusal for an advertised tool called by its bare name, or None.

        2026-12-27: Opus sometimes writes ``delegate_task`` for
        ``mcp__mortimer__delegate_task``. The CLI has no tool of that name: it
        answers the model with an error, never contacts the gateway, and the
        model can try again. None means only "leave it to the CLI". The call is
        never staged, published or run, and it still uses up the call budget.
        """
        if not isinstance(call_id, str) or not call_id:
            return "bad_id"
        if call_id in self.seen_ids or any(item.call_id == call_id for item in staged):
            return "repeated_id"
        if self.call_count + len(staged) >= self.max_tool_calls:
            return "call_cap"
        if self.misnamed_count >= MAX_MISNAMED_CALLS:
            return "unknown_tool"
        return None

    def _settle_misnamed(self, event: dict[str, Any]) -> None:
        """Require the CLI's own error for every bare-name call left to it."""
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else []:
            if (not isinstance(block, dict) or block.get("type") != "tool_result"
                    or not isinstance(block.get("tool_use_id"), str)
                    or block["tool_use_id"] not in self.misnamed):
                continue
            if block.get("is_error") is not True:
                raise SubscriptionCapabilityError("native runtime answered a tool Mortimer did not run")
            self.misnamed.discard(block["tool_use_id"])

    def _refusal_condition(self, native_name: Any, name: str, call_id: Any, arguments: Any,
                           staged: list[_Pending], message_id: Any) -> str | None:
        """Name the first refusal that applies to one tool_use block, or None."""
        if not isinstance(native_name, str) or not native_name.startswith(f"mcp__{_GATEWAY_NAME}__"):
            return "unknown_tool"
        if name not in self.schemas:
            return "unknown_tool"
        if not isinstance(call_id, str) or not call_id:
            return "bad_id"
        if call_id in self.seen_ids or any(item.call_id == call_id for item in staged):
            return "repeated_id"
        if not isinstance(arguments, dict):
            return "bad_arguments"
        if self.call_count + len(staged) >= self.max_tool_calls:
            return "call_cap"
        # Earlier calls of this same assistant message are not in flight yet:
        # only a published batch still awaiting results blocks a new call.
        staged_ids = {item.call_id for item in self.unpublished}
        in_flight = [item for item in self.pending.values() if item.call_id not in staged_ids]
        if self.unpublished and message_id != self.batch_message_id:
            return "pending_in_flight"
        if (in_flight or self.deferred) and not self._joins_published_message(message_id):
            return "pending_in_flight"
        # The gateway matches a call by name and arguments, so two identical
        # calls open at once cannot be told apart.
        if any(item.name == name and item.arguments == arguments
               for item in [*in_flight, *self.deferred, *self.unpublished, *staged]):
            return "duplicate_call"
        return None

    def _joins_published_message(self, message_id: Any) -> bool:
        return isinstance(message_id, str) and message_id == self.published_message_id

    async def _release_deferred(self) -> None:
        """Publish calls that waited for the batch before them to be answered."""
        if self.pending or self.unpublished or not self.deferred or self.closed or self.failure:
            return
        waiting, self.deferred = self.deferred, []
        for item in waiting:
            self.pending[item.call_id] = item
        self.unpublished = waiting
        self.batch_message_id = self.published_message_id
        await self._flush_batch()

    async def _flush_batch(self) -> None:
        """Publish the staged calls of one assistant message as one batch."""
        staged, self.unpublished = self.unpublished, []
        if staged:
            self.published_message_id = self.batch_message_id
        self.batch_message_id = None
        if not staged:
            return
        calls = [SimpleNamespace(id=item.call_id, type="function", function=SimpleNamespace(
            name=item.name, arguments=json.dumps(item.arguments)), model_extra={
            "mortimer_parent_id": self.parent_id, "mortimer_task_id": item.task_id}) for item in staged]
        text = self.message_text
        self.text_message_id = None
        self.message_text = []
        blocks = "\n".join(text)
        content = blocks
        if self.stream:
            # 2026-11-23 (WS-43): spoken text is what was streamed; the block
            # text is only the fallback when no delta arrived for this round.
            content = "".join(self.round_text)
            if not content and blocks:
                await self.queue.put(_TextDelta(blocks))
                content = blocks
            self.round_text = []
        self.published_assistant = {
            "role": "assistant", "content": content or None,
            "tool_calls": [{"id": call.id, "type": "function", "function": {
                "name": call.function.name, "arguments": call.function.arguments},
                **call.model_extra} for call in calls],
        }
        async with self.pending_ready:
            self.pending_ready.notify_all()
        await self.queue.put(SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=content, tool_calls=calls, model_extra={}))], usage=None))

    async def _stderr(self) -> None:
        assert self.process and self.process.stderr
        # Drain without retaining provider diagnostics or prompt material.
        while await self.process.stderr.read(65536):
            pass

    async def _stdout(self) -> None:
        assert self.process and self.process.stdout
        try:
            while raw := await self.process.stdout.readline():
                event = json.loads(raw)
                if not isinstance(event, dict):
                    raise SubscriptionRuntimeError("native stream contains a malformed event")
                if self.unpublished and not self._continues_batch(event):
                    await self._flush_batch()
                if event.get("type") == "control_response":
                    response = event.get("response", {})
                    if (response.get("request_id") != self.initialize_id
                            or response.get("subtype") != "success" or self.initialized.done()):
                        raise SubscriptionCapabilityError("native initialization contract is invalid")
                    self.initialized.set_result(None)
                elif event.get("type") == "control_request":
                    await self._post_tool_hook(event)
                elif event.get("type") == "assistant":
                    message = event.get("message", {})
                    content = message.get("content", []) if isinstance(message, dict) else None
                    if not isinstance(content, list):
                        raise SubscriptionRuntimeError("native assistant content is malformed")
                    # The CLI emits one assistant event per content block, so
                    # "One moment..." and the tool call it introduces arrive as
                    # two events with the same message id. Keep that text and
                    # publish it with the batch (2026-11-23); text of any other
                    # message is not this batch's and is dropped as before.
                    message_id = message.get("id")
                    if not isinstance(message_id, str) or message_id != self.text_message_id:
                        self.text_message_id = message_id
                        self.message_text = []
                    text = self.message_text
                    staged: list[_Pending] = []
                    for block in content:
                        if block.get("type") == "text":
                            text.append(str(block.get("text") or ""))
                        elif block.get("type") == "tool_use":
                            call_id = block.get("id")
                            native_name = block.get("name", "")
                            prefix = f"mcp__{_GATEWAY_NAME}__"
                            name = native_name.removeprefix(prefix)
                            arguments = block.get("input")
                            misnamed = native_name in self.schemas
                            if misnamed:
                                condition = self._misnamed_condition(call_id, staged)
                            else:
                                condition = self._refusal_condition(
                                    native_name, name, call_id, arguments, staged, message_id)
                            if condition is None and not misnamed:
                                try:
                                    from jsonschema import Draft202012Validator
                                    Draft202012Validator(self.schemas[name]).validate(arguments)
                                    bounded_tool_arguments(name, arguments)
                                except Exception:  # noqa: BLE001 — only the condition is logged
                                    condition = "bad_arguments"
                            if condition is not None:
                                # One structured line naming the condition that
                                # fired; never the arguments or the call id.
                                _logger.warning("native_tool_refused condition=%s tool=%s",
                                                condition, name if name in self.schemas else "unknown")
                                raise SubscriptionCapabilityError("native runtime requested an unapproved or excessive tool")
                            if misnamed:
                                self.call_count += 1
                                self.misnamed_count += 1
                                self.seen_ids.add(call_id)
                                self.misnamed.add(call_id)
                                _logger.warning("native_tool_misnamed tool=%s", name)
                                continue
                            staged.append(_Pending(call_id, name, copy.deepcopy(arguments),
                                                   asyncio.get_running_loop().create_future(), self.task_id))
                    if staged:
                        self.call_count += len(staged)
                        self.seen_ids.update(pending.call_id for pending in staged)
                        if self.deferred or (self.pending and not self.unpublished):
                            # The CLI is already running an earlier call of
                            # this message (checked in _refusal_condition).
                            self.deferred.extend(staged)
                            _logger.info("native_tool_deferred calls=%d", len(staged))
                        else:
                            # Stage only; publication waits for the end of this
                            # assistant message so a second call in it can join.
                            for pending in staged:
                                self.pending[pending.call_id] = pending
                                self.unpublished.append(pending)
                            self.batch_message_id = message_id
                elif event.get("type") == "user":
                    self._settle_misnamed(event)
                elif event.get("type") == "result":
                    if (event.get("is_error") is not False or event.get("subtype") != "success"
                            or self.pending or self.deferred or self.misnamed
                            or any(not item.hook_done for item in self.completed.values())):
                        raise SubscriptionRuntimeError("native runtime did not finish successfully")
                    result = event.get("result")
                    if not isinstance(result, str) or not result.strip():
                        raise SubscriptionRuntimeError("native completion contains no assistant text")
                    content = result
                    if self.stream:
                        content = "".join(self.round_text)
                        if not content:
                            await self.queue.put(_TextDelta(result))
                            content = result
                        elif content != result:
                            _logger.info("native_stream_result_differs streamed_chars=%d result_chars=%d",
                                         len(content), len(result))
                        self.round_text = []
                    await self.queue.put(SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                        content=content, tool_calls=[], model_extra={}))], usage=normalize_claude_usage(event.get("usage"))))
                    return
                elif event.get("type") == "stream_event" and self.stream:
                    # Only top-level (not sub-agent) text deltas are spoken.
                    inner = event.get("event")
                    delta = inner.get("delta") if isinstance(inner, dict) else None
                    if (isinstance(inner, dict) and inner.get("type") == "content_block_delta"
                            and event.get("parent_tool_use_id") is None
                            and isinstance(delta, dict) and delta.get("type") == "text_delta"
                            and isinstance(delta.get("text"), str) and delta["text"]):
                        self.round_text.append(delta["text"])
                        await self.queue.put(_TextDelta(delta["text"]))
                elif event.get("type") not in {"system", "stream_event", "rate_limit_event"}:
                    raise SubscriptionRuntimeError("native runtime returned an unsupported event")
            await self._flush_batch()
            raise SubscriptionRuntimeError("native stream ended without a terminal result")
        except Exception as exc:  # noqa: BLE001 — provider stream errors are normalized without payloads
            self.failure = (exc if isinstance(exc, SubscriptionRuntimeError)
                            else SubscriptionRuntimeError("native stream validation failed"))
            async with self.pending_ready:
                self.pending_ready.notify_all()
            if not self.initialized.done():
                self.initialized.set_exception(self.failure)
                self.initialized.exception()  # start() still receives this failure; avoid orphan warnings in probes.
            await self.queue.put(self.failure)

    async def _gateway(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task:
            self.gateway_tasks.add(task)
        pending = None
        try:
            async with asyncio.timeout(max(0.001, self.deadline - time.monotonic())):
                packet = json.loads(await reader.readline())
                gateway_id = packet.get("request_id")
                if (packet.get("nonce") != self.nonce or packet.get("parent_id") != self.parent_id
                        or packet.get("task_id") != self.origin_task_id or not isinstance(gateway_id, str)
                        or gateway_id in self.gateway_requests):
                    raise SubscriptionCapabilityError("native gateway request binding is invalid")
                if packet.get("name") not in self.schemas or not isinstance(packet.get("arguments"), dict):
                    raise SubscriptionCapabilityError("native gateway tool is unavailable")
                from jsonschema import Draft202012Validator
                Draft202012Validator(self.schemas[packet["name"]]).validate(packet["arguments"])
                bounded_tool_arguments(packet['name'], packet['arguments'])
                self.gateway_requests.add(gateway_id)
                # The CLI runs tools only after its message ended.
                await self._flush_batch()
                async with self.pending_ready:
                    await self.pending_ready.wait_for(lambda: self.closed or self.failure or any(
                        not item.claimed and item.name == packet.get("name")
                        and item.arguments == packet.get("arguments") for item in self.pending.values()))
                    candidates = [item for item in self.pending.values() if not item.claimed
                                  and item.name == packet.get("name") and item.arguments == packet.get("arguments")]
                    if self.closed or self.failure or len(candidates) != 1:
                        raise SubscriptionCapabilityError("native gateway call is unrelated or ambiguous")
                    pending = candidates[0]
                    pending.claimed = True
                content = await pending.result
                frame = pending.frame if pending.frame is not None else _result_frame(content, pending.name)
                pending.delivery = asyncio.get_running_loop().create_future()
                self.completed[pending.call_id] = pending
                writer.write(frame)
                await writer.drain()
                self.pending.pop(pending.call_id, None)
                pending.delivery.set_result(True)
                await self._release_deferred()
        except Exception:  # noqa: BLE001 — IPC returns only a fixed refusal, never private exception text
            if pending is not None:
                self.completed.pop(pending.call_id, None)
                if pending.delivery is not None and not pending.delivery.done():
                    pending.delivery.set_result(False)
                self.failure = SubscriptionRuntimeError("native tool result delivery failed", category="transport")
                async with self.pending_ready:
                    self.pending_ready.notify_all()
                await self.queue.put(self.failure)
            try:
                writer.write(b'{"ok":false,"error":"Mortimer refused the native tool continuation."}\n')
                await writer.drain()
            except (ConnectionError, OSError):
                pass
        finally:
            await _close_writer(writer)
            if task:
                self.gateway_tasks.discard(task)

    def _accept_continuation(self, request: Any, completion_args: dict[str, Any]) -> None:
        if request.parent_request_id != self.parent_id or request.workload != self.workload:
            raise SubscriptionCapabilityError("native continuation belongs to a different parent or workload")
        if self.suspended:
            messages = completion_args["messages"]
            if messages[:len(self.messages)] != self.messages:
                raise SubscriptionCapabilityError("native continuation changed its earlier context")
            additions = messages[len(self.messages):]
            if any(message.get("role") not in {"assistant", "tool", "system"} for message in additions):
                raise SubscriptionCapabilityError("native continuation has unsupported additional context")
            assistants = [message for message in additions if message.get("role") == "assistant"]
            if (len(assistants) != 1 or not additions or additions[0] is not assistants[0]
                    or len(additions) < 1 + len(self.pending)):
                raise SubscriptionCapabilityError("native continuation has unsupported additional context")
            assistant = assistants[0]
            calls = assistant.get("tool_calls", [])
            if (not isinstance(calls, list) or len(calls) != len(self.pending)
                    or {call.get("id") for call in calls} != set(self.pending)):
                raise SubscriptionCapabilityError("native assistant tool bindings do not match this task")
            for call in calls:
                pending = self.pending[call["id"]]
                function = call.get("function")
                try:
                    arguments = json.loads(function["arguments"]) if isinstance(function, dict) else None
                except (KeyError, TypeError, ValueError):
                    arguments = None
                if (call.get("type", "function") != "function" or not isinstance(function, dict)
                        or function.get("name") != pending.name or arguments != pending.arguments
                        or call.get("mortimer_parent_id") != self.parent_id
                        or call.get("mortimer_task_id") != pending.task_id):
                    raise SubscriptionCapabilityError("native assistant tool bindings do not match this task")
            if self.published_assistant is not None and assistant != self.published_assistant:
                raise SubscriptionCapabilityError("native continuation changed its published assistant message")
            if self.published_assistant is None and assistant.get("content"):
                raise SubscriptionCapabilityError("native continuation has unsupported additional context")
            replies = additions[1:1 + len(self.pending)]
            constraints = additions[1 + len(self.pending):]
            if any(message.get("role") != "system" or not isinstance(message.get("content"), str)
                   or not message["content"].strip() or set(message) != {"role", "content"}
                   for message in constraints):
                raise SubscriptionCapabilityError("native continuation has unsupported additional context")
            if (len(replies) != len(self.pending)
                    or any(message.get("role") != "tool" for message in replies)
                    or {message.get("tool_call_id") for message in replies} != set(self.pending)
                    or any(message.get("name") != self.pending[message["tool_call_id"]].name
                           or not isinstance(message.get("content"), str) for message in replies)):
                raise SubscriptionCapabilityError("native tool results do not match this task's pending calls")
            # Validate and serialize the entire batch before releasing any
            # result future. A later oversized/malformed result cannot cause
            # partial native continuation or a falsely completed call.
            frames = {message["tool_call_id"]: _result_frame(message["content"], message['name']) for message in replies}
            constraint_text = "\n\n".join(message["content"] for message in constraints)
            _encode_frame({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                            "additionalContext": constraint_text}}, MAX_RESULT_FRAME_BYTES)
            for message in replies:
                pending = self.pending[message["tool_call_id"]]
                pending.constraints = constraint_text
                pending.frame = frames[message["tool_call_id"]]
                pending.result.set_result(message["content"])
            self.suspended = False
            self.messages = copy.deepcopy(messages)
            self.published_assistant = None
        self.task_id = request.task_id

    async def next_completion(self, request: Any, completion_args: dict[str, Any]) -> Any:
        self._accept_continuation(request, completion_args)
        response = await self.queue.get()
        while isinstance(response, _TextDelta):
            response = await self.queue.get()
        if isinstance(response, BaseException):
            raise response
        self.suspended = bool(response.choices[0].message.tool_calls)
        return response

    async def stream_round(self) -> Any:
        """One round as OpenAI-shaped chunks for ``_collect_chat_stream``."""
        while True:
            item = await self.queue.get()
            if isinstance(item, BaseException):
                raise item
            if not isinstance(item, _TextDelta):
                break
            yield SimpleNamespace(id=None, usage=None, choices=[SimpleNamespace(
                delta=SimpleNamespace(content=item.text, tool_calls=None), finish_reason=None)])
        calls = list(item.choices[0].message.tool_calls or [])
        self.suspended = bool(calls)
        if calls:
            delta = SimpleNamespace(content=None, tool_calls=[SimpleNamespace(
                index=index, id=call.id, type="function",
                function=SimpleNamespace(name=call.function.name, arguments=call.function.arguments),
                model_extra=dict(call.model_extra)) for index, call in enumerate(calls)])
            finish = "tool_calls"
        else:
            delta, finish = SimpleNamespace(content=None, tool_calls=None), "stop"
        yield SimpleNamespace(id=None, usage=item.usage,
                              choices=[SimpleNamespace(delta=delta, finish_reason=finish)])

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if not self.initialized.done():
            self.initialized.cancel()
        async with self.pending_ready:
            self.pending_ready.notify_all()
        for item in [*self.pending.values(), *self.deferred]:
            if not item.result.done():
                item.result.cancel()
        try:
            if self.process is not None:
                await _terminate_async(self.process)
        finally:
            # Even unverified process cleanup must close the private gateway
            # and remove its nonce/schema files. The process error propagates;
            # an unverifiable descendant tree is never accepted as success.
            if self.server is not None:
                self.server.close()
                await self.server.wait_closed()
            for task in self.readers + list(self.gateway_tasks):
                task.cancel()
            await asyncio.gather(*self.readers, *self.gateway_tasks, return_exceptions=True)
            self.temp.cleanup()


class ClaudeSubscriptionToolClient:
    def __init__(self, model: str, *, effort: str | None = None):
        if effort is not None and effort not in VOICE_EFFORTS:
            raise SubscriptionCapabilityError("native effort must be low, medium or high")
        self.model = model
        self.effort = effort
        self.base_url = "subscription://claude"
        self.sessions: dict[str, _ClaudeNativeSession] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.active_requests: dict[str, int] = {}
        # Keep failed ownership visible and refuse every future request on
        # this client. Recreating a session is not evidence that the prior
        # provider process tree has been terminated.
        self.failed_cleanup_sessions: dict[str, _ClaudeNativeSession] = {}
        self.cleanup_unverified = False
        # 2026-11-23 (WS-43): at most one launched-but-unbound spare, and the
        # parents whose streamed round has not finished yet.
        self.spares: dict[str, asyncio.Task[Any]] = {}
        self.streaming: set[str] = set()

    def _options(self, stream: bool) -> dict[str, Any]:
        """Keyword options for menus, receipts and sessions; empty at the defaults."""
        options: dict[str, Any] = {}
        if stream:
            options["stream"] = True
        if self.effort:
            options["effort"] = self.effort
        return options

    async def _close_session(self, session: _ClaudeNativeSession) -> None:
        """close_request's cleanup semantics for a session that is not in ``sessions``."""
        try:
            await session.close()
        except BaseException as failure:
            self.failed_cleanup_sessions[session.parent_id] = session
            self.cleanup_unverified = True
            if isinstance(failure, asyncio.CancelledError):
                raise
            raise SubscriptionRuntimeError("native provider cleanup is unverified",
                                           category="cleanup") from None

    def has_spare(self) -> bool:
        return bool(self.spares)

    def prestart(self, request: Any, resolved: Any, completion_args: dict[str, Any]) -> None:
        """Launch a spare provider process for ``request`` before its prompt exists."""
        if self.cleanup_unverified:
            raise SubscriptionRuntimeError("native provider cleanup is unverified; launch refused",
                                           category="cleanup")
        parent = request.parent_request_id
        for key, task in list(self.spares.items()):
            if task.done() and (task.cancelled() or task.exception() is not None):
                del self.spares[key]  # A dead spare cleaned up after itself; it must not block the next.
        if parent in self.sessions or parent in self.spares:
            raise SubscriptionCapabilityError("native spare parent is already in use")
        if self.spares:
            raise SubscriptionCapabilityError("a native spare is already pending")
        if any(message.get("role") != "system" for message in completion_args.get("messages", ())):
            raise SubscriptionCapabilityError("a native spare may carry system context only")
        task = asyncio.create_task(self._prestart(request, resolved, completion_args))
        task.add_done_callback(lambda done: done.cancelled() or done.exception())
        self.spares[parent] = task

    async def _prestart(self, request: Any, resolved: Any,
                        completion_args: dict[str, Any]) -> _ClaudeNativeSession:
        session = None
        try:
            options = self._options(completion_args.get("stream") is True)
            names = [tool.name for tool in request.tools]
            await asyncio.to_thread(record_tool_menu, request.workload, self.model, request.tools, **options)
            identity = await asyncio.to_thread(_validate_native_receipt, self.model, names,
                                               request.tools, **options)
            if self.cleanup_unverified:
                raise SubscriptionRuntimeError("native provider cleanup is unverified; launch refused",
                                               category="cleanup")
            session = _ClaudeNativeSession(request, resolved, completion_args, identity["path"], **options)
            started = time.monotonic()
            await session.launch()
            _logger.info("native_prestart_ready launch_ms=%d", (time.monotonic() - started) * 1000)
            return session
        except BaseException:
            if session is not None:
                try:
                    await session.close()
                except BaseException:
                    self.failed_cleanup_sessions[session.parent_id] = session
                    self.cleanup_unverified = True
            raise

    async def discard_spares(self) -> None:
        tasks = list(self.spares.values())
        self.spares.clear()
        flagged = self.cleanup_unverified
        for task in tasks:
            task.cancel()
        failed = False
        for outcome in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(outcome, _ClaudeNativeSession):  # Finished before the cancel landed.
                try:
                    await self._close_session(outcome)
                except SubscriptionRuntimeError:
                    failed = True
        if failed or (self.cleanup_unverified and not flagged):
            raise SubscriptionRuntimeError("native provider cleanup is unverified", category="cleanup")

    async def _claim_spare(self, request: Any, resolved: Any,
                           completion_args: dict[str, Any]) -> _ClaudeNativeSession | None:
        """The bound pre-started session for this request, or None to launch cold."""
        parent = request.parent_request_id
        spare = self.spares.pop(parent, None)
        if spare is None:
            return None
        waited = time.monotonic()
        try:
            session = await spare
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            _logger.info("native_prestart_miss reason=cancelled")
            return None
        except Exception:  # noqa: BLE001 - the spare cleaned up after itself; run cold
            _logger.info("native_prestart_miss reason=failed")
            return None
        wait_ms = (time.monotonic() - waited) * 1000
        reason = session.matches(request, resolved, completion_args, self.effort)
        if reason is not None:
            _logger.info("native_prestart_miss reason=%s", reason)
            await self._close_session(session)
            return None
        self.sessions[parent] = session
        try:
            await session.bind(request, completion_args)
        except Exception:  # noqa: BLE001 - fall back to a cold launch after verified cleanup
            _logger.info("native_prestart_miss reason=bind_failed")
            await self.close_request(parent)
            return None
        _logger.info("native_prestart_used wait_ms=%d idle_ms=%d", wait_ms,
                     (time.monotonic() - (session.launched_at or waited)) * 1000)
        return session

    async def execute_request(self, request: Any, resolved: Any, completion_args: dict[str, Any]) -> Any:
        if self.cleanup_unverified:
            raise SubscriptionRuntimeError("native provider cleanup is unverified; client cannot be reused",
                                           category="cleanup")
        requested_stream = completion_args.get("stream")
        if (resolved.model != self.model or resolved.route.adapter != "subscription_runtime"
                or completion_args.get("max_tokens") is not None
                or (requested_stream and requested_stream is not True)
                or completion_args.get("response_format") is not None
                or request.attachments or request.extra_body or request.temperature is not None):
            raise SubscriptionCapabilityError("native subscription request has an unsupported capability")
        streaming = requested_stream is True
        options = self._options(streaming)
        parent = request.parent_request_id
        if parent in self.streaming:
            raise SubscriptionCapabilityError("a native stream is still active for this request")
        lock = self.locks.setdefault(parent, asyncio.Lock())
        self.active_requests[parent] = self.active_requests.get(parent, 0) + 1
        try:
            async with lock:
                if self.cleanup_unverified:
                    raise SubscriptionRuntimeError("native provider cleanup is unverified; client cannot be reused",
                                                   category="cleanup")
                if parent in self.streaming:
                    raise SubscriptionCapabilityError("a native stream is still active for this request")
                session = self.sessions.get(parent)
                if session is None:
                    session = await self._claim_spare(request, resolved, completion_args)
                if session is None:
                    names = [tool.name for tool in request.tools]
                    await asyncio.to_thread(record_tool_menu, request.workload, self.model, request.tools, **options)
                    identity = await asyncio.to_thread(_validate_native_receipt, self.model, names,
                                                       request.tools, **options)
                    if self.cleanup_unverified:
                        raise SubscriptionRuntimeError("native provider cleanup is unverified; launch refused",
                                                       category="cleanup")
                    session = _ClaudeNativeSession(request, resolved, completion_args, identity["path"], **options)
                    self.sessions[parent] = session
                    await session.start()
                elif (session.model != resolved.model
                      or getattr(session, "stream", False) != streaming
                      or session.schemas != {tool.name: dict(tool.parameters) for tool in request.tools}
                      or session.descriptions != {tool.name: tool.description for tool in request.tools}):
                    raise SubscriptionCapabilityError("native continuation changed the model or tool registry")
                if streaming:
                    # The lock is released on return; self.streaming refuses a
                    # second request for this parent until the stream ends.
                    session._accept_continuation(request, completion_args)
                    self.streaming.add(parent)
                    return self._stream(parent, session)
                response = await session.next_completion(request, completion_args)
                if self.cleanup_unverified:
                    raise SubscriptionRuntimeError("native provider cleanup is unverified; completion refused",
                                                   category="cleanup")
                if not response.choices[0].message.tool_calls:
                    await self.close_request(parent)
                return response
        except BaseException as failure:
            try:
                await self.close_request(parent)
            except BaseException:
                if isinstance(failure, asyncio.CancelledError):
                    raise failure
                raise
            raise
        finally:
            remaining = self.active_requests[parent] - 1
            if remaining:
                self.active_requests[parent] = remaining
            else:
                self.active_requests.pop(parent)
                if parent not in self.sessions and parent not in self.streaming:
                    self.locks.pop(parent, None)

    async def _stream(self, parent: str, session: _ClaudeNativeSession) -> Any:
        try:
            if self.cleanup_unverified:
                raise SubscriptionRuntimeError("native provider cleanup is unverified; completion refused",
                                               category="cleanup")
            async for chunk in session.stream_round():
                yield chunk
            if self.cleanup_unverified:
                raise SubscriptionRuntimeError("native provider cleanup is unverified; completion refused",
                                               category="cleanup")
            if not session.suspended:
                await self.close_request(parent)
        finally:
            # An early stop or failure is closed by the caller's own failure
            # path (close_model_request), never here.
            self.streaming.discard(parent)
            if parent not in self.sessions and parent not in self.active_requests:
                self.locks.pop(parent, None)

    async def close_request(self, parent_request_id: str) -> None:
        if parent_request_id in self.failed_cleanup_sessions:
            raise SubscriptionRuntimeError("native provider cleanup remains unverified",
                                           category="cleanup")
        session = self.sessions.pop(parent_request_id, None)
        self.streaming.discard(parent_request_id)
        try:
            if session is not None:
                try:
                    await session.close()
                except BaseException as failure:
                    self.failed_cleanup_sessions[parent_request_id] = session
                    self.cleanup_unverified = True
                    if isinstance(failure, asyncio.CancelledError):
                        raise
                    raise SubscriptionRuntimeError("native provider cleanup is unverified",
                                                   category="cleanup") from None
        finally:
            if parent_request_id not in self.active_requests and parent_request_id not in self.streaming:
                self.locks.pop(parent_request_id, None)


async def _gateway_worker(config_path: str) -> None:
    """Explicit MCP server forwards to its private parent; it executes no tool."""
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import TextContent, Tool

    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    tools = {tool["name"]: tool for tool in config["tools"]}
    server = Server(_GATEWAY_NAME)

    @server.list_tools()
    async def list_tools():
        return [Tool(**tool) for tool in tools.values()]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]):
        if name not in tools:
            raise ValueError("Mortimer rejected an unknown tool")
        writer = None
        try:
            reader, writer = await asyncio.open_unix_connection(config["socket"], limit=6 * tool_result_limit(name) + 128)
            packet = {key: config[key] for key in ("nonce", "parent_id", "task_id")}
            packet.update(name=name, arguments=arguments, request_id=uuid.uuid4().hex)
            writer.write(_encode_frame(packet, _request_frame_limit((name,))))
            await writer.drain()
            response = json.loads(await reader.readline())
            if not response.get("ok"):
                raise ValueError("Mortimer refused the tool result")
            return [TextContent(type="text", text=response["content"])]
        except Exception:  # noqa: BLE001 — expose no private socket/config details through MCP
            raise ValueError("Mortimer refused the native tool continuation") from None
        finally:
            if writer is not None:
                await _close_writer(writer)

    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--gateway":
        raise SystemExit("Only the private Mortimer gateway entry point is supported.")
    asyncio.run(_gateway_worker(sys.argv[2]))
