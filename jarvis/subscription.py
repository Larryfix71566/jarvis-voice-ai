"""Official subscription-runtime adapter for isolated text-only calls.

Provider CLIs run as short-lived child processes. They receive no Mortimer
tools, project working directory, project configuration, prompt in argv, or
inherited application environment. Provider-managed sign-in remains outside
the project vault. Tool-capable subscription execution is a separate gate.

One documented exception: the Kimi Code CLI (2.8.1) accepts a print-mode
prompt only as ``--prompt`` in argv; it has no stdin prompt mode. Its prompt
is therefore visible to processes running as the same user for the life of
the call, and is capped at ``KIMI_MAX_PROMPT_BYTES``.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import pwd
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

_logger = logging.getLogger(__name__)


class SubscriptionRuntimeError(RuntimeError):
    """A safe, normalized subscription runtime failure."""

    def __init__(self, message: str, *, category: str = "provider_failure") -> None:
        super().__init__(message)
        self.category = category


class SubscriptionCapabilityError(SubscriptionRuntimeError):
    """The selected installed runtime cannot meet the adapter contract."""

    def __init__(self, message: str) -> None:
        super().__init__(message, category="capability")


_text_owner = ContextVar('subscription_text_owner', default=None)


def _assert_text_owner() -> None:
    owner = _text_owner.get()
    if owner is not None and owner.cleanup_unverified:
        raise SubscriptionRuntimeError('owned subscription cleanup is unverified', category='cleanup')


@contextmanager
def _text_owner_scope(owner):
    token = _text_owner.set(owner)
    try:
        _assert_text_owner()
        try:
            yield
            # Another active call on this owner may have failed its cleanup
            # while this one awaited the runtime. Do not publish its output.
            _assert_text_owner()
        except SubscriptionRuntimeError as exc:
            if exc.category == 'cleanup':
                owner.cleanup_unverified = True
            raise
    finally:
        _text_owner.reset(token)


# These are the only caller environment values copied to a provider process.
# HOME lets the official CLIs find their default provider-managed sign-in store;
# USER/LOGNAME let them find it in the macOS login Keychain (without USER the
# Claude CLI reports "Not logged in" even when signed in; verified live
# 2026-09-29). Neither is a credential. The provider CLI is told to ignore
# user/project behavior configuration. Proxy, API key, endpoint, and arbitrary
# application variables are intentionally not inherited.
_ENV_ALLOWLIST = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE",
    "TMPDIR", "TMP", "TEMP", "SSL_CERT_FILE", "SSL_CERT_DIR",
})

# Which executable runs each provider CLI. The same variable feeds the status
# probe's "installed" check (jarvis.status.subscriptions), so the check and
# the run can never disagree about which binary is meant.
COMMAND_ENV = {
    "claude": "JARVIS_CLAUDE_SUBSCRIPTION_COMMAND",
    "codex": "JARVIS_CODEX_SUBSCRIPTION_COMMAND",
    "kimi": "JARVIS_KIMI_SUBSCRIPTION_COMMAND",
}


_BUNDLED_CODEX = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")


def provider_command(which: str) -> str:
    """Configured command name, shared by diagnostics and invocation builders."""
    return os.environ.get(COMMAND_ENV[which]) or which


def resolve_provider_executable(which: str) -> str | None:
    """Explicit command, PATH command, then the installed macOS Codex bundle.

    Discovery grants no capability/authentication. Exact executable/version
    receipts still gate execution. An explicit broken override never falls
    through to a different executable.
    """
    selected = shutil.which(provider_command(which))
    if selected is not None or os.environ.get(COMMAND_ENV[which]):
        return selected
    if (which == "codex"
            and _BUNDLED_CODEX.is_file() and os.access(_BUNDLED_CODEX, os.X_OK)):
        return str(_BUNDLED_CODEX)
    return None

_CODEX_NO_TOOL_VERIFICATION_ENV = "JARVIS_CODEX_SUBSCRIPTION_NO_TOOLS_VERIFIED"
CODEX_CAPABILITY_RECEIPT_ENV = "JARVIS_CODEX_SUBSCRIPTION_CAPABILITY_RECEIPT"
CODEX_VERIFIED_VERSIONS = frozenset({"codex-cli 0.160.0", "codex-cli 0.163.0-alpha.10.2", "codex-cli 0.163.0-alpha.11"})
_CODEX_CATALOG_ARGUMENT = "<mortimer-pinned-model-catalog>"
# These controls passed installed-CLI loopback positive and hostile-tool
# probes on 0.160.0, 0.163.0-alpha.10.2 and 0.163.0-alpha.11. Each request requires an
# exact binary/model/catalog/invocation receipt, not a version match alone.
# Code Mode's host remains enabled: the selected model requires it even when
# the model-visible tool registry is empty. Disabling the host emits an error
# item, which our strict completion parser correctly rejects.
CODEX_DISABLED_FEATURES = (
    "agent_message_board", "apps", "artifact", "auth_elicitation", "browser_use",
    "browser_use_external", "browser_use_full_cdp_access", "chronicle", "code_mode",
    "computer_use", "context_management", "current_time_reminder",
    "default_mode_request_user_input", "deferred_executor", "deferred_tool_world_state",
    "enable_mcp_apps", "executor_capability_discovery", "goals",
    "guardian_conversation_history_tools", "hooks", "image_generation", "in_app_browser",
    "in_app_chat", "in_app_local_automation", "memories", "multi_agent", "multi_agent_v2",
    "non_prefixed_mcp_tool_names", "plugins", "remote_plugin", "request_permissions_tool",
    "send_message_to_user_async", "shell_snapshot", "shell_snapshot_v2", "shell_tool",
    "skill_mcp_dependency_install", "skill_search", "sleep_tool", "standalone_web_search",
    "tool_call_mcp_elicitation", "tool_suggest", "unified_exec", "view_image",
    "workspace_dependencies", "worktrees", "unbounded_connection_retries",
    "respect_system_proxy", "system_proxy_fallback",
)
CODEX_ISOLATION_CONFIG = {
    "web_search": "disabled", "mcp_servers": {}, "tool_suggest.discoverables": [],
    "tools.update_plan.enabled": False, "tools.experimental_request_user_input.enabled": False,
    "tools.web_search": False, "history.persistence": "none", "analytics.enabled": False,
    "otel.log_user_prompt": False, "otel.log_agent_responses": False,
    "project_doc_max_bytes": 0, "memories.generate_memories": False,
    "check_for_update_on_startup": False, "features.enable_request_compression": False,
}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _json_digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def codex_runtime_identity() -> dict[str, str]:
    """Inspect executable identity only; never read an authentication store."""
    selected = resolve_provider_executable("codex")
    if selected is None:
        raise SubscriptionCapabilityError("Codex subscription command is unavailable")
    executable = Path(selected).resolve()
    try:
        digest = _file_digest(executable)
        with _temp_cwd() as workdir:
            result = subprocess.run(
                [str(executable), "--version"], cwd=workdir,
                env=_subscription_env(workdir), capture_output=True, text=True,
                timeout=5, check=False,
            )
        version = result.stdout.strip()
        if result.returncode != 0 or version not in CODEX_VERIFIED_VERSIONS:
            raise SubscriptionCapabilityError("Codex installed version has no verified capability contract")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SubscriptionCapabilityError("Codex runtime identity could not be verified") from exc
    return {"path": str(executable), "sha256": digest, "version": version}


def retired_codex_pin(model: str) -> bool:
    slug = model.casefold().rsplit("/", 1)[-1]
    return any(slug == pin or slug.startswith(pin + "-")
               for pin in ("gpt-5.6-sol", "gpt-5.6-terra"))


def validate_codex_capability_receipt(model: str) -> tuple[list[str], dict[str, Any]]:
    """Require exact installed binary/model/config evidence, never a bare flag.

    The catalog content is embedded in the receipt. The subprocess launcher
    copies that content to its private request directory; a mutable catalog
    path cannot alter the tool surface between validation and execution.
    Local mock evidence proves tool construction, not account access or billing.
    """
    # Legacy receipts have no workspace exception proof. Do not launch a
    # retired pin or let the provider silently substitute a different model.
    if retired_codex_pin(model):
        raise SubscriptionCapabilityError("Codex pin requires new workspace qualification")
    receipt_path = os.environ.get(CODEX_CAPABILITY_RECEIPT_ENV)
    if not receipt_path:
        raise SubscriptionCapabilityError("Codex no-tools capability receipt is required")
    try:
        path = Path(receipt_path)
        if not path.is_file() or path.stat().st_size > 2_000_000:
            raise ValueError("invalid receipt file")
        receipt = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int
                or receipt.get("schema_version") != 1):
            raise ValueError("invalid receipt schema")
        identity = codex_runtime_identity()
        catalog = receipt["catalog"]
        if (receipt.get("runtime") != "codex" or receipt.get("model") != model
                or receipt.get("executable") != identity
                or receipt.get("proof_kind") != "installed_cli_loopback_mock"
                or receipt.get("advertised_tools") != []
                or receipt.get("terminal_success_without_error_items") is not True
                or receipt.get("negative_unadvertised_tool_rejected") is not True
                or receipt.get("api_credentials_absent") is not True
                or type(receipt.get("real_provider_calls")) is not int
                or receipt.get("real_provider_calls") != 0
                or not isinstance(catalog, dict)
                or not isinstance(catalog.get("models"), list)
                or len(catalog["models"]) != 1
                or catalog["models"][0].get("slug") != model
                or receipt.get("catalog_sha256") != _json_digest(catalog)):
            raise ValueError("capability evidence mismatch")
        argv = _codex_argv(model, command=identity["path"])
        if receipt.get("invocation_sha256") != _json_digest(argv):
            raise ValueError("invocation evidence mismatch")
    except SubscriptionCapabilityError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise SubscriptionCapabilityError("Codex capability receipt does not match this runtime request") from exc
    return argv, catalog


def _subscription_env(temp_dir: str | None = None) -> dict[str, str]:
    """Construct the minimal child environment without API credentials."""
    env = {key: value for key, value in os.environ.items()
           if key in _ENV_ALLOWLIST and value}
    if "USER" not in env:
        # Some launch contexts omit USER; the account name is not a secret.
        try:
            name = pwd.getpwuid(os.getuid()).pw_name
        except (KeyError, OSError):
            name = ""
        if name:
            env["USER"] = name
            env.setdefault("LOGNAME", name)
    if temp_dir is not None:
        # Keep runtime scratch data inside the per-request directory so its
        # lifetime is tied to the provider child process.
        env.update(TMPDIR=temp_dir, TMP=temp_dir, TEMP=temp_dir)
    return env


def _prompt(messages: list[dict[str, Any]]) -> str:
    if any(not isinstance(item, dict) or item.get("role") not in {"system", "user", "assistant"}
           or not isinstance(item.get("content"), str) or item.get("tool_calls")
           for item in messages):
        raise SubscriptionCapabilityError("subscription text input does not support images or tool history")
    return "\n\n".join(
        f"{str(item.get('role', 'user')).upper()}: {item.get('content', '')}"
        for item in messages
    )


def _temp_cwd() -> tempfile.TemporaryDirectory[str]:
    # Do not let an inherited TMPDIR redirect provider execution into the
    # project checkout. Both macOS and Linux provide a system-owned /tmp.
    return tempfile.TemporaryDirectory(prefix="mortimer-subscription-", dir="/tmp")


def _claude_argv(model: str) -> list[str]:
    command = provider_command("claude")
    return [
        command, "--print", "--input-format", "text", "--output-format", "json",
        "--no-session-persistence", "--safe-mode", "--restricted", "--tools", "",
        "--disallowed-tools", "mcp__*", "--permission-prompts", "none",
        "--model", model,
    ]


def _codex_argv(model: str, *, command: str | None = None) -> list[str]:
    """Build a constrained Codex invocation after its no-tools gate is proven."""
    command = command or provider_command("codex")
    argv = [
        command, "exec", "--json", "--ephemeral", "--ignore-user-config",
        "--ignore-rules", "--skip-git-repo-check", "--strict-config",
        "--sandbox", "read-only", "--model", model,
    ]
    for feature in CODEX_DISABLED_FEATURES:
        argv.extend(["--disable", feature])
    argv.extend(["--enable", "code_mode_host"])
    for name, value in CODEX_ISOLATION_CONFIG.items():
        argv.extend(["-c", name + "=" + _canonical_json(value)])
    argv.extend(["-c", "model_catalog_json=" + json.dumps(_CODEX_CATALOG_ARGUMENT), "-"])
    return argv


def _claude_text(stdout: str) -> str:
    """Accept compact pinned results and require all supplied evidence to agree."""
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate field")
            obj[key] = value
        return obj

    def invalid_constant(_value):
        raise ValueError("non-finite number")

    try:
        payload = json.loads(stdout, object_pairs_hook=unique_object,
                             parse_constant=invalid_constant)
    except (TypeError, ValueError, RecursionError):
        raise SubscriptionRuntimeError(
            "Claude returned malformed structured output", category="malformed_output") from None
    if not isinstance(payload, dict) or payload.get("is_error") is not False:
        raise SubscriptionRuntimeError("Claude did not return a successful completion")
    # Restricted text runs have no tools. A nonempty result on a failed,
    # truncated or intermediate event can be diagnostic or provisional text.
    structured = "type" in payload or "subtype" in payload
    if ((structured and (payload.get("type"), payload.get("subtype")) != ("result", "success"))
            or payload.get("stop_reason", "end_turn") not in ("end_turn", "stop_sequence")
            or payload.get("status", "success") not in ("success", "completed")
            or payload.get("is_final", True) is not True
            or payload.get("finish_reason", "stop") not in ("stop", "end_turn", "stop_sequence")
            or any(payload.get(key, False) is not False for key in ("partial", "is_partial", "interrupted"))
            or payload.get("error") is not None or payload.get("errors", []) != []
            or any(payload.get(key) not in (None, []) for key in ("tool_calls", "tool_use", "content"))):
        raise SubscriptionRuntimeError(
            "Claude returned inconsistent completion evidence", category="malformed_output")
    result = payload.get("result")
    if not isinstance(result, str) or not result.strip():
        raise SubscriptionRuntimeError(
            "Claude completion contained no assistant text", category="malformed_output")
    return result


_CODEX_NONTERMINAL_EVENTS = frozenset({
    "thread.started", "turn.started", "item.started", "item.updated", "item.completed",
})


def _codex_text(stdout: str, *, expected_model: str | None = None,
                require_identity: bool = False) -> str:
    """Parse Codex JSONL and require exactly one successful terminal event."""
    lines = [line for line in stdout.splitlines() if line.strip()]
    if not lines:
        raise SubscriptionRuntimeError("Codex returned no structured events", category="malformed_output")
    events: list[dict[str, Any]] = []
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SubscriptionRuntimeError(
                "Codex returned malformed structured output", category="malformed_output") from exc
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise SubscriptionRuntimeError("Codex returned an unrecognized event", category="malformed_output")
        events.append(event)

    terminal_events = [event for event in events
                       if event["type"] in {"turn.completed", "turn.failed", "error"}]
    if len(terminal_events) != 1 or terminal_events[0]["type"] != "turn.completed":
        raise SubscriptionRuntimeError("Codex did not return one successful terminal event")
    if events[-1] is not terminal_events[0]:
        raise SubscriptionRuntimeError("Codex emitted events after its terminal event",
                                       category="malformed_output")
    if any(event["type"] not in _CODEX_NONTERMINAL_EVENTS | {
            "turn.completed", "turn.failed", "error"} for event in events):
        raise SubscriptionRuntimeError("Codex returned an unsupported event type",
                                       category="malformed_output")
    if any(event.get("item", {}).get("type") == "error"
           for event in events if isinstance(event.get("item"), dict)):
        raise SubscriptionRuntimeError("Codex returned a failed item")
    if any(event["item"].get("type") not in {"agent_message", "reasoning"}
           for event in events if isinstance(event.get("item"), dict)):
        raise SubscriptionRuntimeError("Codex text runtime returned a non-text item",
                                       category="capability")

    terminal = terminal_events[0]
    if (any(event.get("cancelled") or event.get("provisional") for event in events)
            or terminal.get("status", "completed") != "completed"):
        raise SubscriptionRuntimeError("Codex completion was not final")
    if any(event["type"].startswith("item.") and not isinstance(event.get("item"), dict)
           for event in events):
        raise SubscriptionRuntimeError("Codex returned incomplete item evidence")
    if expected_model is not None:
        # Never infer an observed model from the requested pin or catalog.
        for event in events:
            for source in (event, event.get("item") or {}):
                if not isinstance(source, dict):
                    raise SubscriptionCapabilityError("Invalid Codex evidence")
                for field in ("model", "model_id"):
                    if field in source and source[field] != expected_model:
                        raise SubscriptionCapabilityError("Codex model identity changed")
        if require_identity and not ("model" in terminal or "model_id" in terminal):
            raise SubscriptionCapabilityError("Missing final Codex model identity")

    messages = [event.get("item") for event in events
                if event["type"] == "item.completed"
                and isinstance(event.get("item"), dict)
                and event["item"].get("type") == "agent_message"]
    if not messages:
        raise SubscriptionRuntimeError("Codex completion contained no assistant text",
                                       category="malformed_output")
    if any(item.get("phase") not in (None, "commentary", "final_answer")
           or item.get("status", "completed") != "completed"
           or item.get("provisional") or item.get("cancelled") for item in messages):
        raise SubscriptionRuntimeError("Codex returned unresolved text")
    if require_identity:
        for field in ("turn_id", "thread_id"):
            ids = [event[field] for event in events if field in event]
            if any(not isinstance(value, str) or not value or value != ids[0] for value in ids):
                raise SubscriptionRuntimeError("Codex returned conflicting turn evidence")
        if any(sum(event["type"] == name for event in events) > 1
               for name in ("thread.started", "turn.started")):
            raise SubscriptionRuntimeError("Codex returned multiple turns")
    if require_identity and sum(item.get("phase") != "commentary" for item in messages) != 1:
        raise SubscriptionRuntimeError("Codex returned multiple possible answers")
    if messages[-1].get("phase") == "commentary" or any(
            item.get("phase") == "final_answer" for item in messages[:-1]):
        raise SubscriptionRuntimeError("Codex returned ambiguous final text")
    text = messages[-1].get("text")
    if not isinstance(text, str) or not text.strip():
        raise SubscriptionRuntimeError("Codex completion contained no assistant text",
                                       category="malformed_output")
    return text


def _failure_category(stderr: str) -> str:
    """Map provider diagnostics to a small safe category vocabulary."""
    detail = stderr.casefold()
    if any(token in detail for token in ("401", "unauthorized", "not logged in", "authentication")):
        return "authentication"
    if any(token in detail for token in ("out of credits", "insufficient credits", "credit balance")):
        return "credit"
    if any(token in detail for token in ("rate limit", "usage limit", "allowance", "quota")):
        return "allowance"
    if any(token in detail for token in ("permission denied", "policy denied", "blocked by policy")):
        return "policy"
    if any(token in detail for token in ("unsupported", "not supported", "model not found")):
        return "capability"
    return "provider_failure"


def _owned_group_absent_after_permission_error(pid: int) -> bool:
    """BSD signal-zero can return EPERM for a vanished group; verify only it.

    This is read-only, selects the exact owned process group, and never prints
    process commands, arguments, environment, or unrelated process metadata.
    An unavailable/denied inspection remains unverified.
    """
    if sys.platform != "darwin":
        return False
    try:
        result = subprocess.run(["/bin/ps", "-g", str(pid), "-o", "pid=,pgid=,stat="],
                                capture_output=True, text=True, timeout=1, check=False,
                                env=_subscription_env())
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip()


def _owned_group_present(pid: int) -> bool:
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError as exc:
        if _owned_group_absent_after_permission_error(pid):
            return False
        raise SubscriptionRuntimeError("owned provider cleanup could not be verified", category="cleanup") from exc
    return True


def _terminate_sync(process: subprocess.Popen[str]) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        process.poll()  # Reap an exited leader while checking its descendants.
        if not _owned_group_present(process.pid):
            break
        time.sleep(0.05)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired as exc:
        raise SubscriptionRuntimeError("owned provider cleanup could not be verified", category="cleanup") from exc
    deadline = time.monotonic() + 2
    while True:
        if not _owned_group_present(process.pid):
            return
        if time.monotonic() >= deadline:
            raise SubscriptionRuntimeError("owned provider descendants remain after cleanup", category="cleanup")
        time.sleep(0.05)


def _materialize_catalog(argv: Sequence[str], workdir: str,
                         catalog: dict[str, Any] | None) -> list[str]:
    if catalog is None:
        return list(argv)
    path = Path(workdir) / "approved-model-catalog.json"
    path.write_text(_canonical_json(catalog), encoding="utf-8")
    path.chmod(0o600)
    return [arg.replace(_CODEX_CATALOG_ARGUMENT, str(path)) for arg in argv]


def _encoded_prompt(prompt: str) -> bytes:
    try:
        return prompt.encode("utf-8")
    except (AttributeError, UnicodeError) as exc:
        raise SubscriptionRuntimeError("subscription prompt is not valid UTF-8 text",
                                       category="malformed_input") from exc


def _run_sync(argv: Sequence[str], prompt: str, timeout: float, *, provider: str,
              catalog: dict[str, Any] | None = None,
              materialize: Callable[[Sequence[str], str], list[str]] | None = None,
              extra_env: dict[str, str] | None = None) -> str:
    """Run one provider child. ``materialize`` (Kimi) fills per-request
    placeholders, including the prompt, into argv; its child gets no stdin."""
    _encoded_prompt(prompt)  # Validate before a text-mode child can be created.
    if os.name != "posix":
        raise SubscriptionCapabilityError(
            f"{provider} subscription runtime requires verified process-group cancellation on this platform"
        )
    with _temp_cwd() as workdir:
        _assert_text_owner()
        process: subprocess.Popen[str] | None = None
        try:
            argv_prompt = materialize is not None
            final_argv = (materialize(argv, workdir) if argv_prompt
                          else _materialize_catalog(argv, workdir, catalog))
            process = subprocess.Popen(
                final_argv, stdin=subprocess.DEVNULL if argv_prompt else subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                cwd=workdir, env={**_subscription_env(workdir), **(extra_env or {})},
                start_new_session=(os.name == "posix"),
            )
            stdout, stderr = process.communicate(
                input=None if argv_prompt else prompt, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            if process is not None:
                _terminate_sync(process)
            # communicate() after wait drains and closes the owned pipe handles.
            if process is not None:
                process.communicate()
            raise SubscriptionRuntimeError(
                f"{provider} subscription runtime timed out", category="timeout") from exc
        except OSError as exc:
            if process is not None:
                _terminate_sync(process)
            raise SubscriptionRuntimeError(
                f"{provider} subscription runtime failed", category="runtime_unavailable") from exc
        except BaseException:
            if process is not None:
                _terminate_sync(process)
            raise
        assert process is not None
        if process.returncode != 0:
            raise SubscriptionRuntimeError(
                f"{provider} subscription runtime failed",
                category=_failure_category(stderr or stdout))
        return stdout


def _run_claude(model: str, messages: list[dict[str, Any]], timeout: float) -> str:
    return _run_claude_response(model, messages, timeout).choices[0].message.content


def _count(source: Any, key: str) -> int | None:
    value = source.get(key) if isinstance(source, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def normalize_claude_usage(source: Any) -> dict[str, int | None]:
    """Preserve token counts only, with Anthropic's inclusive input semantics."""
    counts = [_count(source, key) for key in (
        "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
    return {"prompt_tokens": sum(counts) if all(value is not None for value in counts) else None,
            "completion_tokens": _count(source, "output_tokens"),
            "cache_read_input_tokens": counts[1], "cache_creation_input_tokens": counts[2]}


def _response(text: str, usage: Any) -> Any:
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=text, tool_calls=[]))], usage=usage)


def _claude_response(stdout: str) -> Any:
    text = _claude_text(stdout)
    return _response(text, normalize_claude_usage(json.loads(stdout).get("usage")))


def _codex_response(stdout: str, *, model: str | None = None) -> Any:
    text = _codex_text(stdout, expected_model=model)
    terminal = next(json.loads(line) for line in stdout.splitlines()
                    if line.strip() and json.loads(line).get("type") == "turn.completed")
    usage = terminal.get("usage")
    return _response(text, {"prompt_tokens": _count(usage, "input_tokens"),
                            "completion_tokens": _count(usage, "output_tokens"),
                            "cache_read_input_tokens": _count(usage, "cached_input_tokens"),
                            "cache_creation_input_tokens": None})


def _run_claude_response(model: str, messages: list[dict[str, Any]], timeout: float) -> Any:
    stdout = _run_sync(_claude_argv(model), _prompt(messages), timeout, provider="Claude")
    return _claude_response(stdout)


def _run_codex(model: str, messages: list[dict[str, Any]], timeout: float) -> str:
    """Run Codex only after an operator has recorded no-tools verification.

    The installed Codex runtime's feature flags do not by themselves prove
    every built-in/hosted tool has been removed. Keep this route closed until
    the exact installed version passes the plan's tool-surface acceptance.
    """
    return _run_codex_response(model, messages, timeout).choices[0].message.content


def _run_codex_response(model: str, messages: list[dict[str, Any]], timeout: float) -> Any:
    if os.environ.get(_CODEX_NO_TOOL_VERIFICATION_ENV) != "1":
        raise SubscriptionCapabilityError(
            "Codex subscription text route is disabled until its no-tools runtime capability is verified"
        )
    argv, catalog = validate_codex_capability_receipt(model)
    stdout = _run_sync(argv, _prompt(messages), timeout, provider="Codex", catalog=catalog)
    return _codex_response(stdout, model=model)


async def _terminate_async(process: asyncio.subprocess.Process) -> None:
    # The leader may already have exited while a descendant still holds the
    # pipes open. Signal/check the process group even when returncode is set.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if not await asyncio.to_thread(_owned_group_present, process.pid):
            break
        await asyncio.sleep(0.05)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(process.wait(), timeout=2)
    except asyncio.TimeoutError as exc:
        raise SubscriptionRuntimeError("owned provider cleanup could not be verified", category="cleanup") from exc
    deadline = time.monotonic() + 2
    while True:
        if not await asyncio.to_thread(_owned_group_present, process.pid):
            return
        if time.monotonic() >= deadline:
            raise SubscriptionRuntimeError("owned provider descendants remain after cleanup", category="cleanup")
        await asyncio.sleep(0.05)


async def _run_async(argv: Sequence[str], prompt: str, timeout: float, *, provider: str,
                     catalog: dict[str, Any] | None = None,
                     materialize: Callable[[Sequence[str], str], list[str]] | None = None,
                     extra_env: dict[str, str] | None = None,
                     prestart: ClaudeTextPrestart | None = None) -> str:
    prompt_bytes = _encoded_prompt(prompt)
    if os.name != "posix":
        raise SubscriptionCapabilityError(
            f"{provider} subscription runtime requires verified process-group cancellation on this platform"
        )
    if prestart is not None:
        _assert_text_owner()
        waiting = await prestart.claim(list(argv), prompt_bytes)
        if waiting is not None:
            with waiting.workdir:
                return await _finish_async(waiting.process, prompt_bytes[len(_PRESTART_BYTES):],
                                           timeout, provider=provider)
    with _temp_cwd() as workdir:
        # This runs after a Codex capability-receipt worker returns, rather
        # than treating its earlier preflight as permission to start a child.
        _assert_text_owner()
        argv_prompt = materialize is not None
        try:
            final_argv = (materialize(argv, workdir) if argv_prompt
                          else _materialize_catalog(argv, workdir, catalog))
            process = await asyncio.create_subprocess_exec(
                *final_argv,
                stdin=asyncio.subprocess.DEVNULL if argv_prompt else asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, cwd=workdir,
                env={**_subscription_env(workdir), **(extra_env or {})},
                start_new_session=(os.name == "posix"),
            )
        except OSError as exc:
            raise SubscriptionRuntimeError(
                f"{provider} subscription runtime could not start", category="runtime_unavailable") from exc

        return await _finish_async(process, None if argv_prompt else prompt_bytes, timeout,
                                   provider=provider)


async def _finish_async(process: asyncio.subprocess.Process, stdin: bytes | None,
                        timeout: float, *, provider: str) -> str:
    """Send the rest of the input to a started CLI and return its output."""
    communication = asyncio.create_task(process.communicate(stdin))
    try:
        stdout, stderr = await asyncio.wait_for(asyncio.shield(communication), timeout)
    except asyncio.TimeoutError as exc:
        await _terminate_async(process)
        try:
            await asyncio.wait_for(asyncio.shield(communication), timeout=2)
        except asyncio.TimeoutError:
            communication.cancel()
            await asyncio.gather(communication, return_exceptions=True)
        raise SubscriptionRuntimeError(
            f"{provider} subscription runtime timed out", category="timeout") from exc
    except asyncio.CancelledError:
        cleanup = asyncio.create_task(_terminate_async(process))
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            await asyncio.shield(cleanup)
        try:
            await asyncio.wait_for(asyncio.shield(communication), timeout=2)
        except asyncio.TimeoutError:
            communication.cancel()
            await asyncio.gather(communication, return_exceptions=True)
        raise
    except Exception as exc:
        await _terminate_async(process)
        if not communication.done():
            communication.cancel()
        await asyncio.gather(communication, return_exceptions=True)
        raise SubscriptionRuntimeError(
            f"{provider} subscription runtime failed", category="provider_failure") from exc
    except BaseException:
        await _terminate_async(process)
        if not communication.done():
            communication.cancel()
        await asyncio.gather(communication, return_exceptions=True)
        raise
    if process.returncode != 0:
        raise SubscriptionRuntimeError(
            f"{provider} subscription runtime failed",
            category=_failure_category(stderr.decode("utf-8", errors="replace")
                                       or stdout.decode("utf-8", errors="replace")))
    return stdout.decode("utf-8", errors="replace")


async def _run_claude_async(model: str, messages: list[dict[str, Any]], timeout: float) -> str:
    return (await _run_claude_response_async(model, messages, timeout)).choices[0].message.content


async def _run_claude_response_async(model: str, messages: list[dict[str, Any]], timeout: float,
                                     **options: Any) -> Any:
    stdout = await _run_async(_claude_argv(model), _prompt(messages), timeout,
                              provider="Claude", **options)
    return _claude_response(stdout)


# 2026-12-27 (WS-42, closure plan 10.9 package 3). The CLI gives up after 3
# seconds of silent stdin and starts work when stdin closes. These first bytes
# of every system-led prompt (see _prompt) keep it waiting. They are all it
# holds, so if Mortimer dies and the pipe closes, nothing of his is sent.
_PRESTART_BYTES = b"SYSTEM: "
# A waiting CLI may have read the sign-in and the date when it started.
PRESTART_MAX_AGE_S = 1800.0


@dataclass(frozen=True)
class _WaitingCli:
    process: asyncio.subprocess.Process
    workdir: tempfile.TemporaryDirectory[str]
    argv: list[str]
    started: float
    day: date


class ClaudeTextPrestart:
    """At most one started Claude text CLI, waiting for one request.

    It runs the exact arguments a cold request would, and serves one request.
    Anything unexpected about it means a cold start, never a failed request.
    """

    def __init__(self) -> None:
        self._waiting: _WaitingCli | None = None
        self._starting: asyncio.Task[None] | None = None
        self._stopping: set[asyncio.Task[None]] = set()
        self._renewal: asyncio.TimerHandle | None = None
        self._closed = False

    def schedule(self, model: str) -> None:
        """Have a CLI for `model` waiting soon. Returns at once."""
        if self._closed or os.name != "posix" or (self._starting and not self._starting.done()):
            return
        self._starting = asyncio.create_task(self._start(model))

    async def _start(self, model: str) -> None:
        argv = _claude_argv(model)
        if self._waiting is not None and self._usable(self._waiting, argv):
            return
        self._discard(self._take())
        try:
            workdir = _temp_cwd()
            try:
                process = await asyncio.create_subprocess_exec(
                    *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE, cwd=workdir.name,
                    env=_subscription_env(workdir.name), start_new_session=True)
            except BaseException:
                workdir.cleanup()
                raise
            self._waiting = _WaitingCli(process, workdir, argv, time.monotonic(), date.today())
            process.stdin.write(_PRESTART_BYTES)
            await process.stdin.drain()
            self._renewal = asyncio.get_running_loop().call_later(
                PRESTART_MAX_AGE_S, self.schedule, model)
        except Exception as exc:  # noqa: BLE001 — the request starts its own CLI instead
            self._discard(self._take())
            _logger.info("text_prestart_unavailable error=%s", type(exc).__name__)

    @staticmethod
    def _usable(waiting: _WaitingCli, argv: list[str]) -> bool:
        return (waiting.process.returncode is None and waiting.argv == argv
                and time.monotonic() - waiting.started < PRESTART_MAX_AGE_S
                and waiting.day == date.today())

    def _take(self) -> _WaitingCli | None:
        waiting, self._waiting = self._waiting, None
        if self._renewal is not None:
            self._renewal.cancel()
            self._renewal = None
        return waiting

    async def claim(self, argv: list[str], prompt: bytes) -> _WaitingCli | None:
        """The waiting CLI, now the caller's to finish and stop, or None."""
        if self._starting is not None:
            await asyncio.shield(self._starting)
        waiting = self._take()
        if waiting is not None and self._usable(waiting, argv) and prompt.startswith(_PRESTART_BYTES):
            return waiting
        self._discard(waiting)
        return None

    def _discard(self, waiting: _WaitingCli | None) -> None:
        if waiting is not None:
            task = asyncio.create_task(self._stop(waiting))
            self._stopping.add(task)
            task.add_done_callback(self._stopping.discard)

    async def _stop(self, waiting: _WaitingCli) -> None:
        try:
            # Signalled before its stdin closes, so it never starts a request.
            await _terminate_async(waiting.process)
            await asyncio.wait_for(waiting.process.communicate(), timeout=2)
        except Exception as exc:  # noqa: BLE001 — start no more if one may still be running
            self._closed = True
            _logger.warning("text_prestart_cleanup_failed error=%s", type(exc).__name__)
        finally:
            waiting.workdir.cleanup()

    async def aclose(self) -> None:
        """Stop the waiting CLI. A request already using one keeps it."""
        self._closed = True
        if self._starting is not None:
            await asyncio.shield(self._starting)
        self._discard(self._take())
        if self._stopping:
            await asyncio.gather(*self._stopping)


async def _run_codex_async(model: str, messages: list[dict[str, Any]], timeout: float) -> str:
    return (await _run_codex_response_async(model, messages, timeout)).choices[0].message.content


async def _run_codex_response_async(model: str, messages: list[dict[str, Any]], timeout: float) -> Any:
    if os.environ.get(_CODEX_NO_TOOL_VERIFICATION_ENV) != "1":
        raise SubscriptionCapabilityError(
            "Codex subscription text route is disabled until its no-tools runtime capability is verified"
        )
    argv, catalog = await asyncio.to_thread(validate_codex_capability_receipt, model)
    stdout = await _run_async(argv, _prompt(messages), timeout,
                              provider="Codex", catalog=catalog)
    return _codex_response(stdout, model=model)


# --- Kimi (Moonshot) subscription runtime -----------------------------------
#
# Larry 2026-11-30: the council uses the Kimi subscription, never the paid
# Moonshot API. The official Kimi Code CLI signs in with the membership
# (``kimi login``, provider-managed OAuth under ~/.kimi-code); Mortimer only
# runs it. Facts below were read from the published @moonshot-ai/kimi-code
# 2.8.1 bundle (dist/main.mjs), not assumed:
#   * print mode takes the prompt only as ``--prompt`` (no stdin mode), and
#     refuses ``--prompt`` with ``--yolo``/``--auto``/``--plan``;
#   * ``--agent-file`` selects a Markdown agent whose ``tools: []`` frontmatter
#     leaves no tool active (MCP tools included);
#   * ``--output-format stream-json`` writes one JSON object per line: a
#     ``system.version`` meta first, a ``session.resume_hint`` meta last on
#     success, ``{"role":"assistant",...}`` text, ``{"role":"tool",...}``
#     results, and ``{"type":"error",...}`` on failure;
#   * ``KIMI_DISABLE_TELEMETRY`` and ``KIMI_CODE_NO_AUTO_UPDATE`` switch off
#     telemetry and self-update; ``KIMI_MODEL_*``/``KIMI_API_KEY`` would switch
#     it to an API key and are never forwarded (``_ENV_ALLOWLIST``).
# A run still writes a session under ~/.kimi-code (no switch turns that off)
# and may start MCP servers/hooks from the user's own Kimi config; those are
# outside this receipt and are named in the operator steps.

_KIMI_NO_TOOL_VERIFICATION_ENV = "JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED"
KIMI_CAPABILITY_RECEIPT_ENV = "JARVIS_KIMI_SUBSCRIPTION_CAPABILITY_RECEIPT"
KIMI_VERIFIED_VERSIONS = frozenset({"2.8.1"})
# argv is bounded by ARG_MAX (about 1 MiB on macOS, shared with the
# environment); stay well under it and refuse rather than truncate.
KIMI_MAX_PROMPT_BYTES = 200_000
_KIMI_PROMPT_ARGUMENT = "<mortimer-kimi-prompt>"
_KIMI_AGENT_FILE_ARGUMENT = "<mortimer-kimi-agent-file>"
_KIMI_SKILLS_DIR_ARGUMENT = "<mortimer-kimi-empty-skills-dir>"
KIMI_CHILD_ENV = {"KIMI_DISABLE_TELEMETRY": "1", "KIMI_CODE_NO_AUTO_UPDATE": "1"}
KIMI_AGENT_FILE_TEXT = (
    "---\n"
    "name: mortimer-text-only\n"
    "description: Text-only answers for Mortimer; no tools.\n"
    "tools: []\n"
    "---\n\n"
    "Answer the conversation below with text only. You have no tools.\n"
)
_KIMI_META_TYPES = frozenset({"system.version", "turn.step.retrying", "session.resume_hint"})


def kimi_runtime_identity() -> dict[str, str]:
    """Inspect executable identity only; never read the Kimi sign-in store."""
    selected = resolve_provider_executable("kimi")
    if selected is None:
        raise SubscriptionCapabilityError("Kimi subscription command is unavailable")
    executable = Path(selected).resolve()
    try:
        digest = _file_digest(executable)
        with _temp_cwd() as workdir:
            result = subprocess.run(
                [str(executable), "--version"], cwd=workdir,
                env={**_subscription_env(workdir), **KIMI_CHILD_ENV},
                capture_output=True, text=True, timeout=15, check=False,
            )
        version = result.stdout.strip()
        if result.returncode != 0 or version not in KIMI_VERIFIED_VERSIONS:
            raise SubscriptionCapabilityError("Kimi installed version has no verified capability contract")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SubscriptionCapabilityError("Kimi runtime identity could not be verified") from exc
    return {"path": str(executable), "sha256": digest, "version": version}


def _kimi_argv(model: str, *, command: str | None = None) -> list[str]:
    """The exact print-mode invocation; placeholders are filled per request."""
    command = command or provider_command("kimi")
    return [
        command, "--prompt=" + _KIMI_PROMPT_ARGUMENT,
        "--output-format", "stream-json", "--model", model,
        "--agent-file", _KIMI_AGENT_FILE_ARGUMENT,
        "--skills-dir", _KIMI_SKILLS_DIR_ARGUMENT,
    ]


def _kimi_materializer(prompt: str) -> Callable[[Sequence[str], str], list[str]]:
    """Write the agent file and an empty skills dir into the request directory
    and put the prompt into its one argv slot."""
    if not prompt.strip():
        raise SubscriptionCapabilityError("Kimi print mode requires a non-empty prompt")
    if prompt.lstrip().startswith("/"):
        # A leading slash command (e.g. /goal) changes Kimi's turn mode.
        raise SubscriptionCapabilityError("Kimi subscription prompt cannot start with a slash command")
    if "\x00" in prompt or len(_encoded_prompt(prompt)) > KIMI_MAX_PROMPT_BYTES:
        raise SubscriptionCapabilityError("Kimi subscription prompt is too large for argv delivery")

    def materialize(argv: Sequence[str], workdir: str) -> list[str]:
        agent = Path(workdir) / "mortimer-text-only.md"
        agent.write_text(KIMI_AGENT_FILE_TEXT, encoding="utf-8")
        agent.chmod(0o600)
        skills = Path(workdir) / "empty-skills"
        skills.mkdir(mode=0o700)
        out: list[str] = []
        for arg in argv:
            if arg == "--prompt=" + _KIMI_PROMPT_ARGUMENT:
                out.append("--prompt=" + prompt)
            elif arg == _KIMI_AGENT_FILE_ARGUMENT:
                out.append(str(agent))
            elif arg == _KIMI_SKILLS_DIR_ARGUMENT:
                out.append(str(skills))
            else:
                out.append(arg)
        return out

    return materialize


def validate_kimi_capability_receipt(model: str) -> list[str]:
    """Require exact installed binary/model/agent-file evidence, never a bare flag.

    The receipt comes from scripts/verify_kimi_subscription_capability.py: the
    installed CLI, this exact invocation, a loopback mock provider, no network
    and no sign-in. It proves the CLI sends no tool definitions and that a
    hostile tool call is rejected; it does not prove account access.
    """
    receipt_path = os.environ.get(KIMI_CAPABILITY_RECEIPT_ENV)
    if not receipt_path:
        raise SubscriptionCapabilityError("Kimi no-tools capability receipt is required")
    try:
        path = Path(receipt_path)
        if not path.is_file() or path.stat().st_size > 2_000_000:
            raise ValueError("invalid receipt file")
        receipt = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int
                or receipt.get("schema_version") != 1):
            raise ValueError("invalid receipt schema")
        identity = kimi_runtime_identity()
        if (receipt.get("runtime") != "kimi" or receipt.get("model") != model
                or receipt.get("executable") != identity
                or receipt.get("proof_kind") != "installed_cli_loopback_mock"
                or receipt.get("advertised_tools") != []
                or receipt.get("terminal_success_without_error_items") is not True
                or receipt.get("negative_unadvertised_tool_rejected") is not True
                or receipt.get("api_credentials_absent") is not True
                or type(receipt.get("real_provider_calls")) is not int
                or receipt.get("real_provider_calls") != 0
                or receipt.get("agent_file_sha256")
                != hashlib.sha256(KIMI_AGENT_FILE_TEXT.encode("utf-8")).hexdigest()
                or receipt.get("child_env") != KIMI_CHILD_ENV):
            raise ValueError("capability evidence mismatch")
        argv = _kimi_argv(model, command=identity["path"])
        if receipt.get("invocation_sha256") != _json_digest(argv):
            raise ValueError("invocation evidence mismatch")
    except SubscriptionCapabilityError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise SubscriptionCapabilityError("Kimi capability receipt does not match this runtime request") from exc
    return argv


def _kimi_text(stdout: str) -> str:
    """Parse stream-json strictly: one text answer, no tool activity, no error."""
    events: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SubscriptionRuntimeError(
                "Kimi returned malformed structured output", category="malformed_output") from exc
        if not isinstance(event, dict):
            raise SubscriptionRuntimeError(
                "Kimi returned malformed structured output", category="malformed_output")
        events.append(event)
    if not events:
        raise SubscriptionRuntimeError("Kimi returned no structured events", category="malformed_output")
    if any(event.get("type") == "error" for event in events):
        raise SubscriptionRuntimeError("Kimi did not return a successful completion")
    for event in events:
        role = event.get("role")
        if role == "tool" or (role == "assistant" and event.get("tool_calls")):
            raise SubscriptionRuntimeError("Kimi text runtime returned tool activity",
                                           category="capability")
        if role == "meta":
            if event.get("type") not in _KIMI_META_TYPES:
                raise SubscriptionRuntimeError("Kimi returned an unsupported event type",
                                               category="malformed_output")
        elif role != "assistant":
            raise SubscriptionRuntimeError("Kimi returned an unrecognized event",
                                           category="malformed_output")
    first, last = events[0], events[-1]
    if (first.get("role"), first.get("type")) != ("meta", "system.version") or \
            (last.get("role"), last.get("type")) != ("meta", "session.resume_hint"):
        raise SubscriptionRuntimeError("Kimi did not return one complete successful turn")
    assistant = [i for i, event in enumerate(events) if event.get("role") == "assistant"]
    retries = [i for i, event in enumerate(events) if event.get("type") == "turn.step.retrying"]
    if len(assistant) != 1 or (retries and assistant[0] < retries[-1]):
        raise SubscriptionRuntimeError("Kimi did not return exactly one assistant answer",
                                       category="malformed_output")
    text = events[assistant[0]].get("content")
    if not isinstance(text, str) or not text.strip():
        raise SubscriptionRuntimeError("Kimi completion contained no assistant text",
                                       category="malformed_output")
    return text


def _kimi_response(stdout: str) -> Any:
    # stream-json carries no token counts; unknown is None, never 0.
    return _response(_kimi_text(stdout), {"prompt_tokens": None, "completion_tokens": None,
                                          "cache_read_input_tokens": None,
                                          "cache_creation_input_tokens": None})


def _kimi_gate(model: str) -> list[str]:
    if os.environ.get(_KIMI_NO_TOOL_VERIFICATION_ENV) != "1":
        raise SubscriptionCapabilityError(
            "Kimi subscription text route is disabled until its no-tools runtime capability is verified"
        )
    return validate_kimi_capability_receipt(model)


def _run_kimi_response(model: str, messages: list[dict[str, Any]], timeout: float) -> Any:
    prompt = _prompt(messages)
    materialize = _kimi_materializer(prompt)
    argv = _kimi_gate(model)
    stdout = _run_sync(argv, prompt, timeout, provider="Kimi",
                       materialize=materialize, extra_env=KIMI_CHILD_ENV)
    return _kimi_response(stdout)


async def _run_kimi_response_async(model: str, messages: list[dict[str, Any]], timeout: float) -> Any:
    prompt = _prompt(messages)
    materialize = _kimi_materializer(prompt)
    argv = await asyncio.to_thread(_kimi_gate, model)
    stdout = await _run_async(argv, prompt, timeout, provider="Kimi",
                              materialize=materialize, extra_env=KIMI_CHILD_ENV)
    return _kimi_response(stdout)


def _assert_text_capabilities(kwargs: dict[str, Any]) -> None:
    if kwargs.get("max_tokens") is not None:
        raise SubscriptionCapabilityError("subscription runtime cannot enforce max_tokens")
    if kwargs.get("stream") or kwargs.get("response_format") is not None:
        raise SubscriptionCapabilityError("subscription text runtime does not support requested output capability")
    if kwargs.get("temperature") is not None or kwargs.get("extra_body"):
        raise SubscriptionCapabilityError("subscription text runtime cannot enforce provider generation parameters")


class _Completions:
    def __init__(self, model: str, timeout: float):
        self.model = model
        self.timeout = timeout
        self.cleanup_unverified = False

    def create(self, **kwargs: Any) -> Any:
        if kwargs.get("tools"):
            raise SubscriptionRuntimeError("subscription text adapter does not support Mortimer tools")
        _assert_text_capabilities(kwargs)
        with _text_owner_scope(self):
            return _run_claude_response(str(kwargs.get("model") or self.model),
                               list(kwargs.get("messages") or []), self.timeout)


class _AsyncCompletions(_Completions):
    prestart: ClaudeTextPrestart | None = None  # Set by a caller that keeps one waiting.

    async def create(self, **kwargs: Any) -> Any:
        if kwargs.get("tools"):
            raise SubscriptionRuntimeError("subscription text adapter does not support Mortimer tools")
        _assert_text_capabilities(kwargs)
        options = {} if self.prestart is None else {"prestart": self.prestart}
        with _text_owner_scope(self):
            return await _run_claude_response_async(str(kwargs.get("model") or self.model),
                                           list(kwargs.get("messages") or []), self.timeout, **options)


class SubscriptionTextClient:
    """OpenAI-shaped client for explicitly enabled text-only Claude calls."""
    def __init__(self, model: str, *, timeout: float = 120.0):
        self.base_url = "subscription://claude"
        self.chat = SimpleNamespace(completions=_AsyncCompletions(model, timeout))

    @property
    def cleanup_unverified(self):
        return self.chat.completions.cleanup_unverified


class SubscriptionSyncTextClient:
    def __init__(self, model: str, *, timeout: float = 120.0):
        self.base_url = "subscription://claude"
        self.chat = SimpleNamespace(completions=_Completions(model, timeout))

    @property
    def cleanup_unverified(self):
        return self.chat.completions.cleanup_unverified


class _CodexCompletions(_Completions):
    def create(self, **kwargs: Any) -> Any:
        if kwargs.get("tools"):
            raise SubscriptionRuntimeError("Codex subscription text adapter does not support Mortimer tools")
        _assert_text_capabilities(kwargs)
        with _text_owner_scope(self):
            return _run_codex_response(str(kwargs.get("model") or self.model),
                              list(kwargs.get("messages") or []), self.timeout)


class _AsyncCodexCompletions(_CodexCompletions):
    async def create(self, **kwargs: Any) -> Any:
        if kwargs.get("tools"):
            raise SubscriptionRuntimeError("Codex subscription text adapter does not support Mortimer tools")
        _assert_text_capabilities(kwargs)
        with _text_owner_scope(self):
            return await _run_codex_response_async(str(kwargs.get("model") or self.model),
                                          list(kwargs.get("messages") or []), self.timeout)


class CodexSubscriptionTextClient:
    """OpenAI-shaped, gated text-only client for the user's Codex subscription."""
    def __init__(self, model: str, *, timeout: float = 120.0):
        self.base_url = "subscription://codex"
        self.chat = SimpleNamespace(completions=_AsyncCodexCompletions(model, timeout))

    @property
    def cleanup_unverified(self):
        return self.chat.completions.cleanup_unverified


class CodexSubscriptionSyncTextClient:
    def __init__(self, model: str, *, timeout: float = 120.0):
        self.base_url = "subscription://codex"
        self.chat = SimpleNamespace(completions=_CodexCompletions(model, timeout))

    @property
    def cleanup_unverified(self):
        return self.chat.completions.cleanup_unverified


class _KimiCompletions(_Completions):
    def create(self, **kwargs: Any) -> Any:
        if kwargs.get("tools"):
            raise SubscriptionRuntimeError("Kimi subscription text adapter does not support Mortimer tools")
        _assert_text_capabilities(kwargs)
        with _text_owner_scope(self):
            return _run_kimi_response(str(kwargs.get("model") or self.model),
                                      list(kwargs.get("messages") or []), self.timeout)


class _AsyncKimiCompletions(_KimiCompletions):
    async def create(self, **kwargs: Any) -> Any:
        if kwargs.get("tools"):
            raise SubscriptionRuntimeError("Kimi subscription text adapter does not support Mortimer tools")
        _assert_text_capabilities(kwargs)
        with _text_owner_scope(self):
            return await _run_kimi_response_async(str(kwargs.get("model") or self.model),
                                                  list(kwargs.get("messages") or []), self.timeout)


class KimiSubscriptionTextClient:
    """OpenAI-shaped, gated text-only client for the user's Kimi subscription."""
    def __init__(self, model: str, *, timeout: float = 120.0):
        self.base_url = "subscription://kimi"
        self.chat = SimpleNamespace(completions=_AsyncKimiCompletions(model, timeout))

    @property
    def cleanup_unverified(self):
        return self.chat.completions.cleanup_unverified


class KimiSubscriptionSyncTextClient:
    def __init__(self, model: str, *, timeout: float = 120.0):
        self.base_url = "subscription://kimi"
        self.chat = SimpleNamespace(completions=_KimiCompletions(model, timeout))

    @property
    def cleanup_unverified(self):
        return self.chat.completions.cleanup_unverified
