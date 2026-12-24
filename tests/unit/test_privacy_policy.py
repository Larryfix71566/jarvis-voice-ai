import pytest

from jarvis.model_routing import AccessRoute, ModelRouteError
from jarvis.privacy_policy import DataPolicy, PrivacyLevel, assert_route_allowed, strictest


def _route(privacy):
    return AccessRoute("test", "test", "test", None, privacy)


def test_unlabeled_data_defaults_to_confidential():
    assert DataPolicy().level == "confidential"


def test_strictest_policy_wins_when_context_is_combined():
    result = strictest(DataPolicy("approved_external", "web"),
                       DataPolicy("local_only", "vault"))
    assert result.level == "local_only"
    assert result.source == "web+vault"


def test_external_route_is_rejected_for_confidential_data():
    with pytest.raises(ModelRouteError, match="requires 'confidential'"):
        assert_route_allowed(_route("approved_external"), DataPolicy())


def test_confidential_route_is_allowed_for_confidential_data():
    assert_route_allowed(_route("confidential"), DataPolicy())


def test_local_only_is_stricter_than_confidential():
    assert PrivacyLevel.LOCAL_ONLY > PrivacyLevel.CONFIDENTIAL


def test_a_long_agent_run_keeps_a_valid_policy_label():
    """Three specialist runs died with ValueError at their sixth or seventh
    tool call (Larry's session, 2026-12-24): the label repeated itself every
    round until it passed the 4,096 character limit."""
    from jarvis.privacy_policy import issue_tool_result, make_tool_execution_scope, validate_tool_result

    floor = DataPolicy("approved_external", "configured-workload:developer")
    acquired = None
    for number in range(60):
        policy = strictest(DataPolicy("approved_external", "delegated-agent:developer"), floor)
        if acquired is not None:
            policy = strictest(policy, acquired)
        scope = make_tool_execution_scope("run", f"task:{number}", f"call-{number}", "repo_search", {}, policy)
        source, _ = validate_tool_result(scope, issue_tool_result(
            scope, '{"ok":true}', DataPolicy("approved_external", "verified-host-tool-source"), "repository:x"))
        acquired = strictest(source, acquired or policy)
    assert acquired.source.split("+") == [
        "delegated-agent:developer", "configured-workload:developer", "verified-host-tool-source"]


def test_repeated_sources_never_lower_the_level():
    low, high = DataPolicy("approved_external", "a"), DataPolicy("confidential", "a")
    assert strictest(low, high, low) == DataPolicy("confidential", "a")
