"""Per-attempt capture, driven by the real executor with in-process clients.

No provider, network, account or stored record is involved.
"""
import asyncio
from dataclasses import asdict, replace
from types import SimpleNamespace
from uuid import UUID

import pytest

from jarvis import execution_capture as C
from jarvis.execution_attribution import Catalog
from jarvis.execution_capture import AttemptCapture
from jarvis.model_execution import (
    ModelAdmissionController, ModelContextMessage, ModelExecutionEvent, ModelExecutionInputError,
    ModelExecutionRequest, ModelToolCall, ModelToolReference, execute_chat,
)
from jarvis.model_routing import AccessRoute, ModelRouteError, ResolvedModelRoute
from jarvis.privacy_policy import DataPolicy

PARENT, TASK, FIRST, RETRY, OTHER = (str(UUID(int=i)) for i in range(1, 6))
PRIVATE = "synthetic-private-marker"
PUBLIC = DataPolicy("approved_external", PRIVATE)
CATALOG = Catalog(frozenset({"developer"}), frozenset({"test"}),
                  frozenset({("m", "test", "saygm", "saygm_credit")}),
                  frozenset({"search", "lookup"}))
SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}}
TOOLS = tuple(ModelToolReference(name, SCHEMA) for name in ("search", "lookup"))
REQUEST = ModelExecutionRequest("developer", TASK, PARENT, PRIVATE, data_policy=PUBLIC)


def route(privacy="confidential"):
    return ResolvedModelRoute(
        workload="developer", profile_name="test", model="m", provider="test",
        base_url="https://example.invalid", identity="test/m",
        route=AccessRoute("saygm", "saygm_gateway", "saygm_credit", "SAYGM_API_KEY", privacy,
                          capabilities=("text", "tools", "streaming")),
        api_key_env="SAYGM_API_KEY")


def reply(text=PRIVATE, calls=(), usage=None):
    return SimpleNamespace(id=PRIVATE, usage=usage, choices=[SimpleNamespace(
        message=SimpleNamespace(content=text, tool_calls=[SimpleNamespace(
            id=identity, type="function",
            function=SimpleNamespace(name=name, arguments='{"q": "%s"}' % PRIVATE))
            for identity, name in calls]))])


def client(answer=None, *, before=None):
    async def create(**_kwargs):
        if before is not None:
            await before()
        if isinstance(answer, Exception):
            raise answer
        return reply() if answer is None else answer
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def stream(*fragments):
    async def chunks():
        for text in fragments:
            yield SimpleNamespace(id="s", usage=None, choices=[SimpleNamespace(
                index=0, finish_reason=None, delta=SimpleNamespace(content=text, tool_calls=None))])
        yield SimpleNamespace(id="s", usage=None, choices=[SimpleNamespace(
            index=0, finish_reason="stop", delta=SimpleNamespace(content=None, tool_calls=None))])
    return chunks()


def capture(request=REQUEST, attempt=FIRST, **kwargs):
    return AttemptCapture(request, CATALOG, attempt_id=attempt, **kwargs)


async def watched(request=REQUEST, model=None, *, attempt=FIRST, resolved=None, forward=None, **kwargs):
    """Run the real executor the way the module docstring shows."""
    watch = capture(request, attempt)
    try:
        result = await execute_chat(request, resolved or route(),
                                    client_factory=lambda _route: model or client(),
                                    event_sink=watch.sink(forward),
                                    admission=ModelAdmissionController(), **kwargs)
    except BaseException as exc:  # noqa: BLE001 — the test inspects the call's own error
        return watch.finish(error=exc), exc, watch
    return watch.finish(result=result), result, watch


def event(sequence, kind, **kwargs):
    kwargs.setdefault("data_policy", PUBLIC)
    return ModelExecutionEvent(TASK, PARENT, sequence, kind, **kwargs)


def reachable(value, seen=None):
    """Every string a capture still holds, following its attributes."""
    seen = set() if seen is None else seen
    if id(value) in seen or isinstance(value, (type(None), int, float, bool, type)):
        return set()
    seen.add(id(value))
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        parts = [*value, *value.values()]
    elif isinstance(value, (list, tuple, set, frozenset)):
        parts = value
    else:
        parts = getattr(value, "__dict__", {}).values()
    return set().union(*(reachable(part, seen) for part in parts))


async def test_a_real_call_is_captured_without_its_content():
    call = ModelToolCall("earlier", "lookup", {"q": PRIVATE})
    request = replace(REQUEST, tools=TOOLS, context=(
        ModelContextMessage("assistant", "", PUBLIC, tool_calls=(call,)),
        ModelContextMessage("tool", PRIVATE, PUBLIC, name="lookup", tool_call_id="earlier")))
    usage = SimpleNamespace(prompt_tokens=7, completion_tokens=0, total_tokens=7)
    report, result, watch = await watched(request, client(reply(calls=[("next", "search")], usage=usage)))
    row = report.attribution
    assert report.complete and report.gaps == ()
    assert (row.outcome, row.workload, row.attempt_id) == ("completed", "developer", FIRST)
    assert (row.result_model, row.provider, row.billing) == ("m", "test", "saygm_credit")
    # What the model asked for, and what it was given from an earlier round.
    assert (row.requested_tools, row.supplied_tool_results) == (("search",), ("lookup",))
    assert (row.prompt_tokens, row.completion_tokens) == (7, 0)
    assert result.text == PRIVATE
    assert PRIVATE not in repr(asdict(report)) and PRIVATE not in reachable(watch)


async def test_content_is_not_held_while_the_call_is_running():
    held = []
    watch = capture()

    def look(_event):
        held.append(reachable(watch))

    await execute_chat(replace(REQUEST, stream_text=True), route(),
                       client_factory=lambda _: client(stream(PRIVATE, PRIVATE)),
                       event_sink=watch.sink(look), event_sink_policy=DataPolicy("local_only", "t"),
                       admission=ModelAdmissionController())
    assert len(held) > 4 and all(PRIVATE not in strings for strings in held)


async def test_missing_usage_stays_unknown():
    report, *_ = await watched()
    assert report.complete
    assert report.attribution.prompt_tokens is report.attribution.completion_tokens is None


async def test_streaming_delivers_the_same_text_and_keeps_none_of_it(monkeypatch):
    monkeypatch.setattr(C, "MAX_EVENTS", 8)
    fragments = [f"{PRIVATE}-{i} " for i in range(50)]
    heard = []
    report, result, watch = await watched(
        replace(REQUEST, stream_text=True), client(stream(*fragments)),
        forward=lambda item: heard.append(item.text_delta) if item.text_delta else None,
        event_sink_policy=DataPolicy("local_only", "test"))
    assert heard == fragments and result.text == "".join(fragments)
    assert report.complete and report.attribution.outcome == "completed"
    assert not any(PRIVATE in text for text in reachable(watch))


async def test_a_streamed_call_still_needs_the_owners_sink_policy():
    request = replace(REQUEST, stream_text=True)
    report, error, _ = await watched(request, client(stream("x")))
    assert type(error) is ModelExecutionInputError
    assert report.gaps == ("no_events",) and report.attribution.outcome == "incomplete"


@pytest.mark.parametrize("kind", ["plain", "awaited", "raising"])
async def test_the_callers_own_sink_behaves_as_without_capture(kind):
    async def run(wrap):
        seen = []

        async def awaited(item):
            await asyncio.sleep(0)
            seen.append(item)

        def raising(item):
            seen.append(item)
            raise RuntimeError("the caller's sink failed")

        sink = {"plain": seen.append, "awaited": awaited, "raising": raising}[kind]
        result = await execute_chat(REQUEST, route(), client_factory=lambda _: client(),
                                    event_sink=wrap(sink), admission=ModelAdmissionController())
        return seen, replace(result, duration_ms=0)

    watch = capture()
    assert await run(watch.sink) == await run(lambda sink: sink)


async def test_interleaved_attempts_match_an_independent_list():
    gate = asyncio.Event()
    waiting = 0

    async def meet():
        nonlocal waiting
        waiting += 1
        if waiting == 2:
            gate.set()
        await gate.wait()

    child = replace(REQUEST, task_id=f"subagent:{PARENT}:1", tools=TOOLS)
    truth = {FIRST: (TASK, "completed", ()), RETRY: (TASK, "failed", ()),
             OTHER: (child.task_id, "completed", ("search",))}
    (failed, error, _) = await watched(model=client(RuntimeError(PRIVATE)), attempt=RETRY)
    both = await asyncio.gather(
        watched(model=client(before=meet), attempt=FIRST),
        watched(child, client(reply(calls=[("c", "search")]), before=meet), attempt=OTHER))
    assert str(error) == PRIVATE and PRIVATE not in repr(failed)
    rows = [failed.attribution, *(report.attribution for report, *_ in both)]
    assert {row.attempt_id: (row.task_id, row.outcome, row.requested_tools) for row in rows} == truth
    assert failed.complete and all(report.complete for report, *_ in both)


async def test_timeout_is_a_complete_failure():
    report, error, _ = await watched(replace(REQUEST, timeout_s=0.05),
                                     client(before=lambda: asyncio.sleep(30)))
    assert isinstance(error, TimeoutError) and report.complete
    assert (report.attribution.outcome, report.attribution.reason) == ("failed", "timeout")
    assert "provider_request" in report.attribution.evidence


async def test_cancellation_during_the_call():
    reached = asyncio.Event()

    async def block():
        reached.set()
        await asyncio.sleep(30)

    task = asyncio.create_task(watched(model=client(before=block)))
    await reached.wait()
    task.cancel()
    report, error, _ = await task
    assert isinstance(error, asyncio.CancelledError) and report.complete
    assert report.attribution.outcome == "cancelled"


async def test_cancellation_after_the_completed_event_is_not_a_delivery():
    kinds = []

    def cancel_on_completed(item):
        kinds.append(item.event_type)
        if item.event_type == "completed":
            asyncio.current_task().cancel()

    outcome = []

    async def run():
        outcome.append(await watched(forward=cancel_on_completed))

    with pytest.raises(asyncio.CancelledError):
        await asyncio.create_task(run())
    [(report, error, _)] = outcome
    assert kinds[-2:] == ["completed", "cancelled"]
    assert isinstance(error, asyncio.CancelledError) and report.complete
    assert report.attribution.outcome == "cancelled" and report.attribution.result_model is None


@pytest.mark.parametrize("context,level", [
    ((ModelContextMessage("user", PRIVATE, DataPolicy("local_only", PRIVATE)),), "local_only"),
    ((PRIVATE,), "confidential"),  # The executor's default for plain text.
    ((), "approved_external"),
])
async def test_a_refusal_before_any_event_reports_the_strictest_content(context, level):
    request = replace(REQUEST, context=context,
                      workload="developer", stream_text=True)
    report, error, _ = await watched(request)  # Refused: no sink policy, or privacy.
    assert isinstance(error, (ModelRouteError, ModelExecutionInputError))
    assert report.attribution.privacy == level
    assert report.gaps == ("no_events",) and report.attribution.outcome == "incomplete"


async def test_only_the_owner_can_name_a_refusal():
    request = replace(REQUEST, data_policy=DataPolicy("local_only", PRIVATE))
    unnamed, error, _ = await watched(request)
    assert isinstance(error, ModelRouteError)
    assert unnamed.attribution.reason is None and "no_events" in unnamed.gaps
    named = capture(request).finish(error=error, refused="privacy")
    assert named.complete
    assert (named.attribution.outcome, named.attribution.reason) == ("refused", "privacy")
    # A refusal that contradicts observed events has no attribution.
    watch = capture()
    watch.observe(event(1, "queued"))
    report = watch.finish(refused="privacy")
    assert report.attribution is None and report.gaps == ("conflict",)
    assert capture().finish(refused=PRIVATE).gaps == ("conflict",)


async def test_a_sealed_attempt_ignores_late_and_second_use():
    report, result, watch = await watched()
    assert watch.observe(event(99, "failed", error_code="timeout")) is False
    assert watch.finish(error=RuntimeError()) is report
    assert watch.finish(result=result) is report
    assert not watch._attempt.events and watch._attempt.request is None


def test_completed_event_alone_proves_nothing():
    watch = capture()
    assert watch.observe(event(1, "started")) and watch.observe(event(2, "completed"))
    report = watch.finish()
    assert report.attribution.outcome == "incomplete" and report.gaps == ("no_outcome",)


def test_repeats_and_reordering_are_harmless():
    watch = capture()
    for item in (event(1, "queued"), event(3, "text_delta", text_delta=PRIVATE), event(1, "queued"),
                 event(2, "started"), event(3, "text_delta", text_delta=PRIVATE),
                 event(4, "failed", error_code="timeout"), event(2, "started")):
        assert watch.observe(item)
    report = watch.finish(error=TimeoutError())
    assert report.complete and report.attribution.reason == "timeout"


@pytest.mark.parametrize("items", [
    (event(1, "queued"), event(1, "started")),
    (event(1, "text_delta", text_delta="x"), event(1, "queued")),
    (event(1, "queued"), event(1, "text_delta", text_delta="x")),
    (event(1, "queued"), event(1, "queued", data_policy=DataPolicy("local_only"))),
    (event(1, "cancelled"),),                       # The call failed instead.
    (event(1, "failed"), event(2, "started")),
    (event(1, "completed"), event(2, "started"), event(3, "failed")),
])
def test_contradictions_have_no_attribution(items):
    watch = capture()
    for item in items:
        watch.observe(item)
    report = watch.finish(error=RuntimeError(PRIVATE))
    assert report.attribution is None and "conflict" in report.gaps and not report.complete


@pytest.mark.parametrize("other", [{"task_id": OTHER}, {"parent_request_id": OTHER}])
async def test_another_attempts_records_are_refused(other):
    watch = capture()
    assert watch.observe(event(1, "queued"))
    assert watch.observe(replace(event(2, "failed"), **other)) is False
    assert watch.observe(event(2, "completed"))
    _, result, _ = await watched()
    report = watch.finish(result=replace(result, **other))
    assert report.gaps == ("foreign",)
    assert report.attribution.outcome == "incomplete" and report.attribution.result_model is None


@pytest.mark.parametrize("sequences,error", [
    ((1, 3), RuntimeError()), ((2, 3), RuntimeError()), ((1,), RuntimeError()),
    ((1, 2), KeyboardInterrupt()),
])
def test_lost_events_are_reported(sequences, error):
    watch = capture()
    for sequence in sequences:
        watch.observe(event(sequence, "failed" if sequence == 3 else "progress",
                            **({} if sequence == 3 else {"progress_stage": "provider_request"})))
    assert watch.finish(error=error).gaps == ("missing",)


async def test_a_result_without_its_completed_event_is_reported():
    _, result, _ = await watched()
    watch = capture()
    watch.observe(event(1, "queued"))
    report = watch.finish(result=result)
    assert report.gaps == ("missing",) and report.attribution.outcome == "completed"


def test_kept_events_are_bounded_and_the_outcome_survives(monkeypatch):
    monkeypatch.setattr(C, "MAX_EVENTS", 5)
    watch = capture()
    for sequence in (*range(1, 200), *range(1, 200)):  # Then the same events again.
        watch.observe(event(sequence, "tool_result", tool_name="search", tool_call_id=PRIVATE))
        assert len(watch._attempt.events) <= 5
    watch.observe(event(200, "failed", error_code="timeout"))
    report = watch.finish(error=TimeoutError())
    assert report.gaps == ("overflow",)
    assert (report.attribution.outcome, report.attribution.reason) == ("failed", "timeout")


def test_out_of_order_tracking_is_bounded(monkeypatch):
    monkeypatch.setattr(C, "MAX_OUT_OF_ORDER", 4)
    watch = capture()
    for sequence in range(10, 200, 2):
        watch.observe(event(sequence, "text_delta", text_delta="x"))
    assert len(watch._ahead) == 4
    assert watch.finish(error=RuntimeError()).gaps == ("missing", "overflow")


@pytest.mark.parametrize("bad", [
    None, PRIVATE, event(1, PRIVATE), event(0, "queued"), event(True, "queued"),
    event("1", "queued"), event(1, "tool_request", tool_name=PRIVATE),
    event(1, "queued", data_policy=None), event(1, "progress", progress_stage=PRIVATE),
])
async def test_records_outside_the_inventory_never_reach_the_report(bad):
    watch = capture()
    assert watch.observe(bad) is False
    report = watch.finish(error=RuntimeError(PRIVATE))
    assert "invalid" in report.gaps and PRIVATE not in repr(report)


async def test_a_result_outside_the_inventory_is_not_a_delivery():
    report, result, _ = await watched(resolved=replace(route(), model="unlisted"))
    assert result.model == "unlisted"  # The call itself is untouched.
    assert report.gaps == ("invalid",)
    assert report.attribution.outcome == "incomplete" and "unlisted" not in repr(report)


@pytest.mark.parametrize("request_,kwargs", [
    (REQUEST, {"attempt": "not-an-id"}), (REQUEST, {"attempt": None}),
    (replace(REQUEST, task_id="free text"), {}), (replace(REQUEST, workload="unlisted"), {}),
    (REQUEST, {"requested_profile": PRIVATE}), (REQUEST, {"selected_route": PRIVATE}),
    (replace(REQUEST, data_policy=None), {}), (None, {}),
])
async def test_an_unbound_capture_accepts_nothing_and_never_stops_the_call(request_, kwargs):
    watch = capture(request_, **kwargs)
    result = await execute_chat(REQUEST, route(), client_factory=lambda _: client(),
                                event_sink=watch.sink(), admission=ModelAdmissionController())
    assert result.text == PRIVATE
    report = watch.finish(result=result)
    assert report.attribution is None and report.gaps == ("unbound",)


async def test_a_fault_inside_capture_never_reaches_the_call(monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError(PRIVATE)

    watch = capture()
    monkeypatch.setattr(C._Attempt, "add", broken)
    result = await execute_chat(REQUEST, route(), client_factory=lambda _: client(),
                                event_sink=watch.sink(), admission=ModelAdmissionController())
    assert result.text == PRIVATE
    report = watch.finish(result=result)
    assert report.attribution is None and not report.complete and PRIVATE not in repr(report)


def test_owner_labels_are_reported_when_listed():
    report = capture(requested_profile="test", selected_route="saygm").finish(refused="budget")
    row = report.attribution
    assert (row.requested_profile, row.selected_route, row.reason) == ("test", "saygm", "budget")
