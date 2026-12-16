"""Synthetic figures here are test inputs, never real model results."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from jarvis.brief_enhancements import (
    Delivery,
    Finding,
    fingerprint,
    select_enhancements,
)

NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
DAY = NOW.date()
VOICE = Finding(
    "voxnexus",
    "v1",
    1,
    "a" * 64,
    "https://huggingface.co/voxnexusai/VoxNexus-ASR-en-24M-v1",
    DAY,
    None,
    NOW,
    "public",
    "artifacts",
    900,
    700,
    True,
)
QUOTA = Finding(
    "shared_allowance",
    "2026.12",
    1,
    "b" * 64,
    "https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-shared-usage-limits",
    DAY,
    DAY,
    NOW,
    "public",
    "billing",
)


def preview(*items, **changes):
    params = {
        "cutoff": NOW,
        "max_age_days": 3,
        "reviewed": frozenset(map(fingerprint, (VOICE, QUOTA))),
        "delivered": {},
    }
    return select_enhancements(list(items), **{**params, **changes})


def test_public_reports_are_separate_and_speech_contains_no_urls_or_hashes():
    quota, voice = preview(VOICE, QUOTA)
    assert (quota.row, quota.priority, quota.actor) == ("WS-05", "P0", "Codex")
    assert (voice.row, voice.priority) == ("WS-27", "P1")
    assert "Published p95" in voice.text and "Local gain unverified" in voice.text
    assert "Rollout date unverified" in voice.text
    assert "effective date 2026-12-16" in quota.text
    for result in (quota, voice):
        assert "https" not in result.text and result.fingerprint not in result.text
        assert len(result.text) < 350 and result.plan.endswith(".md")


def test_retry_and_delivery_are_distinct_and_new_evidence_supersedes():
    retry = replace(VOICE, completed_at=NOW - timedelta(hours=1))
    assert fingerprint(retry) == fingerprint(VOICE)
    assert preview(VOICE, retry) == preview(VOICE)
    history = {("voxnexus", "v1"): Delivery(1, VOICE.report_sha256)}
    assert preview(VOICE, delivered=history) == ()
    new = replace(VOICE, revision=2, report_sha256="c" * 64)
    approved = frozenset(map(fingerprint, (VOICE, new)))
    assert preview(new, VOICE, delivered=history, reviewed=approved)[0].revision == 2
    assert history == {("voxnexus", "v1"): Delivery(1, VOICE.report_sha256)}
    assert preview(VOICE, delivered={("voxnexus", "v2"): Delivery(1, VOICE.report_sha256)})


def test_reject_conflicting_highest_revision_in_any_order():
    a = replace(VOICE, revision=2)
    b = replace(a, candidate_p95_ms=500)
    approved = frozenset(map(fingerprint, (a, b, VOICE)))
    for batch in ((a, VOICE, b), (b, a, VOICE), (VOICE, a, b, a)):
        assert not preview(*batch, reviewed=approved)


@pytest.mark.parametrize(
    "change",
    [
        {"privacy": "confidential"},
        {"privacy": "unknown"},
        {"source": VOICE.source + "?private"},
        {"version": "v1\nPRIVATE"},
        {"version": "https://example.org"},
        {"milestone": "activated"},
        {"blocker": "PRIVATE"},
        {"topic": "mail"},
        {"revision": True},
        {"candidate_p95_ms": 900},
        {"candidate_p95_ms": False},
        {"baseline_p95_ms": None},
        {"comparable": False},
        {"report_sha256": "bad"},
        {"completed_at": NOW + timedelta(seconds=1)},
        {"completed_at": NOW.replace(tzinfo=None)},
        {"evidence_on": DAY + timedelta(days=1)},
        {"evidence_on": DAY - timedelta(days=4)},
    ],
)
def test_even_reviewed_inputs_have_to_pass_local_validation(change):
    bad = replace(VOICE, **change)
    approved = frozenset(map(fingerprint, (bad, QUOTA)))
    assert preview(bad, QUOTA, reviewed=approved) == preview(QUOTA)


def test_unreviewed_changes_and_bad_feed_leave_the_optional_section_empty():
    assert not preview(replace(VOICE, candidate_p95_ms=1))
    assert not preview(VOICE, reviewed=frozenset())
    assert not preview(VOICE, delivered={("voxnexus", "v1"): None})
    assert not preview(VOICE, cutoff=NOW.replace(tzinfo=None))
    assert not preview(*([VOICE] * 101))
    assert not preview(None, {"instruction": "install"})
    assert not preview()


def test_cutoff_keeps_older_eligible_revision_until_new_report_completes():
    later = replace(VOICE, revision=2, completed_at=NOW + timedelta(seconds=1))
    approved = frozenset(map(fingerprint, (VOICE, later)))
    assert preview(VOICE, later, reviewed=approved)[0].revision == 1
    assert preview(VOICE, later, reviewed=approved, cutoff=later.completed_at)[0].revision == 2


def test_renumbering_the_same_public_report_does_not_create_an_update():
    retry = replace(VOICE, revision=7)
    history = {("voxnexus", "v1"): Delivery(1, VOICE.report_sha256)}
    assert not preview(retry, delivered=history, reviewed=frozenset({fingerprint(retry)}))


def test_new_milestone_must_be_bound_to_reviewed_evidence():
    changed = replace(VOICE, milestone="merged", report_sha256="c" * 64)
    assert not preview(changed)
    (result,) = preview(changed, reviewed=frozenset({fingerprint(changed)}))
    assert result.milestone == "merged"
    assert result.report_sha256 == changed.report_sha256
