"""Synthetic attribution checks. No provider, DB, environment or runner required."""

from dataclasses import asdict, replace
from uuid import UUID

import pytest

from jarvis.execution_attribution import Catalog, Evidence, project
from jarvis.model_execution import (
    ModelExecutionEvent,
    ModelExecutionRequest,
    ModelExecutionResult,
    ModelToolCall,
)
from jarvis.privacy_policy import DataPolicy

PARENT, TASK, FIRST, RETRY, OTHER = (str(UUID(int=i)) for i in range(1, 6))
PRIVATE = "synthetic-private-marker"
CATALOG = Catalog(
    frozenset({"voice_supervisor", "analyst"}),
    frozenset({"requested"}),
    frozenset({("observed", "fixture", "subscription", "subscription")}),
    frozenset({"search"}),
)
PUBLIC = DataPolicy("approved_external", PRIVATE)
REQUEST = ModelExecutionRequest("analyst", TASK, PARENT, PRIVATE, data_policy=PUBLIC)
RESULT = ModelExecutionResult(
    TASK,
    PARENT,
    "observed",
    "fixture",
    "subscription",
    "subscription",
    PRIVATE,
    PUBLIC,
    prompt_tokens=0,
    completion_tokens=12,
    duration_ms=6.5,
    provider_extras={"hidden": PRIVATE},
    response_id=PRIVATE,
)


def event(sequence, kind, **kwargs):
    return ModelExecutionEvent(TASK, PARENT, sequence, kind, PUBLIC, **kwargs)


def reject(*items):
    with pytest.raises(ValueError, match="Invalid or conflicting") as exc:
        project(items, CATALOG)
    assert PRIVATE not in str(exc.value)


def test_direct_and_delegated_requests_do_not_inherit_each_others_models():
    direct = replace(REQUEST, parent_request_id=OTHER, workload="voice_supervisor")
    child = replace(REQUEST, task_id=f"subagent:{PARENT}:1")
    a, b, c = project(
        [
            Evidence(FIRST, direct),
            Evidence(RETRY, replace(REQUEST, workload="voice_supervisor")),
            Evidence(OTHER, child, "requested", "subscription"),
            Evidence(OTHER, replace(RESULT, task_id=child.task_id)),
        ],
        CATALOG,
    )
    assert a.parent_request_id != b.parent_request_id == c.parent_request_id
    assert a.workload == b.workload == "voice_supervisor"
    assert a.result_model is b.result_model is None
    assert c.workload == "analyst" and c.requested_profile == "requested"
    assert c.result_model == "observed" and c.provider == "fixture"
    assert c.billing == c.selected_route == c.result_route == "subscription"
    assert c.prompt_tokens == 0 and c.completion_tokens == 12 and c.duration_ms == 6.5


def test_refusal_requires_explicit_guard_and_does_not_infer_dispatch():
    refused = Evidence(
        FIRST,
        replace(REQUEST, data_policy=DataPolicy("local_only", PRIVATE)),
        "requested",
        "subscription",
        "privacy",
    )
    (row,) = project([refused, refused], CATALOG)
    assert (row.outcome, row.reason, row.privacy) == ("refused", "privacy", "local_only")
    assert row.evidence == ("request", "guard")
    assert row.billing is row.prompt_tokens is row.result_model is row.result_route is None
    reject(refused, Evidence(FIRST, RESULT))
    reject(refused, Evidence(FIRST, event(1, "started")))


def test_retry_late_completion_and_replayed_records():
    failed = Evidence(FIRST, event(2, "failed", error_code="timeout"))
    late = Evidence(RETRY, event(4, "completed"))
    result = Evidence(RETRY, RESULT)
    a, b = project(
        [
            failed,
            late,
            result,
            result,
            failed,
            late,
            Evidence(FIRST, event(1, "started")),
            Evidence(RETRY, event(3, "progress", progress_stage="response_received")),
            Evidence(RETRY, event(2, "progress", progress_stage="provider_request")),
        ],
        CATALOG,
    )
    assert (a.attempt_id, a.outcome, a.reason) == (FIRST, "failed", "timeout")
    assert a.result_model is None
    assert (b.attempt_id, b.outcome, b.completion_tokens) == (RETRY, "completed", 12)
    assert b.evidence == ("provider_request", "response_received", "events", "result")


def test_payloads_never_project_and_strictest_label_wins():
    call = ModelToolCall(PRIVATE, "search", {"q": PRIVATE}, PRIVATE, {"hidden": PRIVATE})
    rows = [
        Evidence(FIRST, REQUEST),
        Evidence(FIRST, event(1, "text_delta", text_delta=PRIVATE)),
        Evidence(
            FIRST,
            replace(
                event(2, "tool_request", tool_name="search", tool_call_id=PRIVATE),
                data_policy=DataPolicy("confidential", PRIVATE),
            ),
        ),
        Evidence(FIRST, replace(RESULT, tool_calls=(call,))),
        Evidence(RETRY, event(1, "failed", error_code=PRIVATE)),
    ]
    completed, failed = project(rows, CATALOG)
    assert completed.requested_tools == ("search",) and completed.privacy == "confidential"
    assert failed.reason == "other"
    assert PRIVATE not in repr((asdict(completed), asdict(failed), rows))


@pytest.mark.parametrize("kind", ["cancelled", "failed", "completed", "started"])
def test_event_alone_does_not_establish_provider_identity(kind):
    (row,) = project([Evidence(None, event(1, kind))], CATALOG)
    assert row.attempt_id is row.result_model is row.billing is row.workload is None
    assert row.outcome == ("incomplete" if kind == "started" else kind)


@pytest.mark.parametrize(
    "bad",
    [
        Evidence(PRIVATE, REQUEST),
        Evidence(FIRST, replace(REQUEST, parent_request_id=PRIVATE)),
        Evidence(FIRST, replace(REQUEST, task_id=PRIVATE)),
        Evidence(FIRST, replace(REQUEST, task_id=f"subagent:{OTHER}:2")),
        Evidence(FIRST, replace(REQUEST, workload=PRIVATE)),
        Evidence(FIRST, REQUEST, requested_profile=PRIVATE),
        Evidence(FIRST, REQUEST, selected_route=PRIVATE),
        Evidence(FIRST, REQUEST, refused_before_dispatch=PRIVATE),
        Evidence(FIRST, event(1, PRIVATE)),
        Evidence(FIRST, event(1, "progress", progress_stage=PRIVATE)),
        Evidence(FIRST, event(1, "tool_request", tool_name=PRIVATE)),
        Evidence(FIRST, event(True, "started")),
        Evidence(FIRST, replace(RESULT, model=PRIVATE)),
        Evidence(FIRST, replace(RESULT, provider=PRIVATE)),
        Evidence(FIRST, replace(RESULT, route=PRIVATE)),
        Evidence(FIRST, replace(RESULT, billing=PRIVATE)),
        Evidence(FIRST, replace(RESULT, prompt_tokens=True)),
        Evidence(FIRST, replace(RESULT, completion_tokens=-1)),
        Evidence(FIRST, replace(RESULT, duration_ms=float("nan"))),
        Evidence(FIRST, RESULT, requested_profile="requested"),
    ],
)
def test_untrusted_labels_and_metrics_rejected_without_echo(bad):
    reject(bad)


@pytest.mark.parametrize(
    "left,right",
    [
        (REQUEST, replace(RESULT, parent_request_id=OTHER)),
        (REQUEST, replace(RESULT, task_id=OTHER)),
        (REQUEST, replace(REQUEST, workload="voice_supervisor")),
        (event(1, "queued"), event(1, "started")),
        (event(1, "completed"), event(2, "started")),
        (event(1, "cancelled"), RESULT),
        (RESULT, replace(RESULT, prompt_tokens=8)),
    ],
)
def test_conflicting_joins_fail_closed(left, right):
    reject(Evidence(FIRST, left), Evidence(FIRST, right))


def test_unknown_attempts_are_never_joined_and_routes_must_match():
    reject(Evidence(None, REQUEST), Evidence(None, RESULT))
    reject(Evidence(None, REQUEST), Evidence(FIRST, RESULT))
    reject(Evidence(FIRST, REQUEST), Evidence(None, RESULT))
    reject(Evidence(FIRST, REQUEST, selected_route="local"), Evidence(FIRST, RESULT))


@pytest.mark.parametrize("iteration", ["0", "123456", "1234567", "-1", PRIVATE])
def test_real_subagent_task_format_is_bounded(iteration):
    item = Evidence(FIRST, replace(REQUEST, task_id=f"subagent:{PARENT}:{iteration}"))
    if iteration in {"0", "123456"}:
        assert project([item], CATALOG)[0].task_id == item.record.task_id
    else:
        reject(item)


@pytest.mark.parametrize(
    "prefix,size",
    [
        ("memory-extraction", 24),
        ("memory-replay", 24),
        ("memory-fold", 32),
    ],
)
def test_memory_task_and_parent_must_match(prefix, size):
    key = prefix + ":" + "a" * size
    item = Evidence(FIRST, replace(REQUEST, parent_request_id=key, task_id=key))
    assert project([item], CATALOG)[0].parent_request_id == key
    reject(Evidence(FIRST, replace(item.record, task_id=TASK)))


def test_delayed_events_do_not_weaken_restriction_or_claim_dispatch():
    private = replace(REQUEST, data_policy=DataPolicy("local_only", PRIVATE))
    (row,) = project([Evidence(FIRST, event(2, "started")), Evidence(FIRST, private)], CATALOG)
    assert row.privacy == "local_only" and row.outcome == "incomplete"
    assert row.evidence == ("request", "events")
    assert row.provider is row.result_model is None


def test_tool_request_and_supplied_result_are_independent_observations():
    a, b = project(
        [
            Evidence(FIRST, event(2, "tool_request", tool_name="search", tool_call_id=PRIVATE)),
            Evidence(RETRY, event(1, "tool_result", tool_name="search", tool_call_id=PRIVATE)),
        ],
        CATALOG,
    )
    assert a.requested_tools == ("search",) and a.supplied_tool_results == ()
    assert b.requested_tools == () and b.supplied_tool_results == ("search",)
    assert a.outcome == b.outcome == "incomplete"
    assert PRIVATE not in repr((a, b))
