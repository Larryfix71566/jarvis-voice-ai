"""Offline replay of host observations. No subprocess, account access or activation."""

import re
from dataclasses import dataclass

from jarvis.subscription import (
    SubscriptionCapabilityError,
    _codex_argv,
    _codex_text,
    retired_codex_pin,
)


@dataclass(frozen=True, kw_only=True)
class CodexEvidence:
    """Effective settings after inherited config, managed policy and CLI precedence.

    All facts must come from the host, independently of model output. The
    qualified pin is scoped to this workspace, executable and invocation.
    """

    version: str
    executable: str
    pin: str
    qualified_pin: str
    workspace: str
    operation: str
    endpoint: str
    billing: str
    privacy: str
    sandbox: str
    approval: str
    reviewer: str
    tier: str
    effort: str
    approved_effort: str
    managed_allowed: bool
    web: bool
    memory: bool
    mcp: bool
    tools: bool
    paid_fallback: bool


def require_supported_pin(pin: str, workspace: str) -> None:
    """Apply the Dec 23 Codex retirement to canonical host model IDs."""
    if workspace not in ("affected", "daybreak_blue", "uae_residency"):
        raise SubscriptionCapabilityError("Unresolved workspace applicability")
    if not isinstance(pin, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", pin):
        raise SubscriptionCapabilityError("Missing or noncanonical model pin")
    if workspace == "affected" and retired_codex_pin(pin):
        raise SubscriptionCapabilityError("Retired Codex pin")


def replay_codex(evidence: CodexEvidence, argv: list[str], transcript: str) -> str:
    """Check one inert restricted request. Never retry or follow a substitution.

    A replacement must arrive as its own independently qualified new request.
    Compare the complete invocation so overrides at either level cannot hide
    behind the effective settings. A manual review grants no execution rights.
    """
    e = evidence
    require_supported_pin(e.pin, e.workspace)
    if (
        e.version != "codex-cli 0.180.0"
        or not isinstance(e.executable, str)
        or not e.executable.startswith("/")
        or e.pin != e.qualified_pin
        or e.operation != "new"
        or e.endpoint != "openai"
        or e.billing != "subscription"
        or e.privacy != "public"
        or e.sandbox != "read-only"
        or e.approval != "never"
        or e.reviewer not in ("absent", "manual")
        or e.tier != "standard"
        or e.effort != e.approved_effort
        or e.effort not in ("low", "medium", "high")
        or e.managed_allowed is not True
        or any(
            flag is not False
            for flag in (e.web, e.memory, e.mcp, e.tools, e.paid_fallback)
        )
        or argv != _codex_argv(e.pin, command=e.executable)
    ):
        raise SubscriptionCapabilityError("Unqualified restricted invocation")
    return _codex_text(transcript, expected_model=e.pin, require_identity=True)
