"""Offline, read-only WS-13 preview. No transport or delivery acknowledgement.

The trusted local caller supplies reviewed public evidence, including the
comparison conditions and limitations in a separate report. Never pass
untrusted report prose through to the confidential brief. A review digest
binds the exact fields below, but is not a signature or a delivery receipt.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta


@dataclass(frozen=True)
class _Topic:
    title: str
    source: str
    row: str
    plan: str
    recommendation: str
    priority: str
    actor: str


_TOPICS = {
    "shared_allowance": _Topic(
        "Shared subscription allowance",
        "https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-shared-usage-limits",
        "WS-05",
        "MORTIMER_MODEL_USE_ENHANCEMENTS_PLAN.md",
        "Check both clients against the same allowance and verify independent resets.",
        "P0",
        "Codex",
    ),
    "voxnexus": _Topic(
        "VoxNexus English 24M",
        "https://huggingface.co/voxnexusai/VoxNexus-ASR-en-24M-v1",
        "WS-27",
        "MORTIMER_ENHANCEMENT_IMPLEMENTATION_PLAN_2026-10-18.md",
        "Propose a paired test against Nano with the same router and local voice.",
        "P1",
        "Codex",
    ),
}
_BLOCKERS = {
    "rollout": "Workspace rollout is unverified.",
    "billing": "Billing protections need verification.",
    "artifacts": "Model files and terms need verification.",
    "local_test": "Mac performance remains unverified.",
}


@dataclass(frozen=True)
class Finding:
    """A host-created summary referencing an independently reviewed report."""

    topic: str
    version: str
    revision: int
    report_sha256: str
    source: str
    evidence_on: date
    effective_on: date | None
    completed_at: datetime
    privacy: str
    blocker: str
    # Published measurements only. Both values use the same conditions,
    # checked by the reviewer. They are not Mortimer performance receipts.
    baseline_p95_ms: int | None = None
    candidate_p95_ms: int | None = None
    comparable: bool = False
    # Highest implementation milestone confirmed by the separate public report.
    # Deployment and live delivery are deliberately outside this preview.
    milestone: str = "unverified"


@dataclass(frozen=True)
class Delivery:
    revision: int
    report_sha256: str


@dataclass(frozen=True)
class Preview:
    topic: str
    version: str
    revision: int
    fingerprint: str
    report_sha256: str
    milestone: str
    row: str
    plan: str
    priority: str
    actor: str
    text: str


def _utc(value: object) -> bool:
    return type(value) is datetime and value.utcoffset() == timedelta(0)


def _digest(value: object) -> bool:
    return type(value) is str and bool(re.fullmatch("[0-9a-f]{64}", value))


def fingerprint(item: Finding) -> str:
    """Publication identity ignores import time, so polling is idempotent."""
    record = asdict(item)
    del record["completed_at"]
    raw = json.dumps(record, sort_keys=True, separators=(",", ":"), default=date.isoformat)
    return hashlib.sha256(raw.encode()).hexdigest()


def _eligible(item: Finding, cutoff: datetime, max_age_days: int) -> bool:
    if (
        type(item) is not Finding
        or type(item.topic) is not str
        or item.topic not in _TOPICS
        or item.milestone not in ("unverified", "proposed", "implemented", "merged")
        or item.privacy != "public"
        or item.source != _TOPICS[item.topic].source
        or type(item.version) is not str
        or not re.fullmatch(r"v?[0-9]{1,4}(?:[.][0-9]{1,4}){0,3}", item.version)
        or type(item.revision) is not int
        or not 1 <= item.revision <= 2**31 - 1
        or not _digest(item.report_sha256)
        or not _utc(item.completed_at)
        or item.completed_at > cutoff
        or type(item.evidence_on) is not date
        or item.evidence_on > item.completed_at.date()
        or (cutoff.date() - item.evidence_on).days > max_age_days
        or (item.effective_on is not None and type(item.effective_on) is not date)
    ):
        return False
    if item.topic == "shared_allowance":
        return (
            item.blocker in ("rollout", "billing")
            and item.comparable is False
            and item.baseline_p95_ms is None
            and item.candidate_p95_ms is None
        )
    return (
        item.blocker in ("artifacts", "local_test")
        and item.comparable is True
        and type(item.candidate_p95_ms) is int
        and type(item.baseline_p95_ms) is int
        and 0 < item.candidate_p95_ms < item.baseline_p95_ms <= 600_000
    )


def _preview(item: Finding, key: str) -> Preview:
    topic = _TOPICS[item.topic]
    timing = (
        "Rollout date unverified."
        if item.effective_on is None
        else f"Reported effective date {item.effective_on.isoformat()}."
    )
    comparison = ""
    if item.topic == "voxnexus":
        comparison = (
            f" Published p95 latency improved from {item.baseline_p95_ms} "
            f"to {item.candidate_p95_ms} milliseconds. Local gain unverified."
        )
    text = (
        f"{topic.title} {item.version}. Evidence from {item.evidence_on.isoformat()}. "
        f"{timing}{comparison} {_BLOCKERS[item.blocker]} {topic.recommendation}"
    )
    return Preview(
        item.topic,
        item.version,
        item.revision,
        key,
        item.report_sha256,
        item.milestone,
        topic.row,
        topic.plan,
        topic.priority,
        topic.actor,
        text,
    )


def select_enhancements(
    items: list[Finding],
    *,
    cutoff: datetime,
    max_age_days: int,
    reviewed: frozenset[str],
    delivered: dict[tuple[str, str], Delivery],
) -> tuple[Preview, ...]:
    """Preview the latest eligible evidence per finding/version at the UTC cutoff.

    reviewed comes from the local reviewer, never from the feed. delivered is
    the caller's confirmed high-water mark per topic/version. Selection never
    changes it. Suppress ambiguous revisions rather than falling back to an
    older finding. An empty result means omit the entire optional section.
    """
    if (
        not _utc(cutoff)
        or type(max_age_days) is not int
        or max_age_days < 0
        or type(items) is not list
        or len(items) > 100
        or type(reviewed) is not frozenset
        or type(delivered) is not dict
    ):
        return ()
    latest: dict[tuple[str, str], dict[str, Finding]] = {}
    for item in items:
        if not _eligible(item, cutoff, max_age_days):
            continue
        key = fingerprint(item)
        if key not in reviewed:
            continue
        identity = (item.topic, item.version)
        if identity in delivered:
            seen = delivered[identity]
            if (
                type(seen) is not Delivery
                or type(seen.revision) is not int
                or seen.revision <= 0
                or not _digest(seen.report_sha256)
                or item.revision <= seen.revision
            ):
                continue
        group = latest.setdefault(identity, {})
        if group:
            highest = next(iter(group.values())).revision
            if item.revision < highest:
                continue
            if item.revision > highest:
                group.clear()
        group[key] = item
    choices = []
    for identity, group in latest.items():
        if len(group) != 1:
            continue
        key, item = next(iter(group.items()))
        if identity in delivered and delivered[identity].report_sha256 == item.report_sha256:
            continue
        choices.append(_preview(item, key))
    return tuple(sorted(choices, key=lambda x: (x.priority, x.topic, x.version))[:3])
