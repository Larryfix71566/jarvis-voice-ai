"""What each tool can change (WS-38, the step before the 3B attempt ledger).

The request-resolution design note (docs/reviews/2026-11-19-…, section 7) says
a request that changed something must not be tried again without Larry's word.
That needs to know which tools change things. Nothing reads this yet.

A tool that is not listed counts as changing something. READ means calling it
twice leaves everything as calling it once would: no stored data, screen,
one-time permission or limited allowance is used up. A tool that only reads
for some arguments is listed by the most it can do.
"""
from __future__ import annotations

from typing import Iterable

READ = "read"
SPEND = "spend"          # Changes nothing, but uses a limited allowance.
WRITE = "write"          # Changes something on this Mac.
SEND = "send"            # Leaves this Mac in a form other people can see.
SELF_EDIT = "self-edit"  # Starts or changes work on Mortimer's own code.
UNKNOWN = "unknown"

TOOL_EFFECTS: dict[str, str] = {
    **dict.fromkeys((
        # Specialists' tools, by server.
        "get_current_time", "resolve_date_expression", "date_add", "date_diff",
        "list_notes", "search_notes", "get_note", "search_sessions",
        "memory_review_list", "memory_search", "memory_graph_view",
        "kb_search", "kb_read", "kb_neighbors",
        "list_reminders",
        "get_weather", "get_weather_radar", "sports_scores", "research_status",
        "get_system_status", "get_top_processes",
        "git_status", "git_log", "git_diff_summary", "list_actions",
        "app_list", "app_read", "app_build_status",
        "repo_read_file", "repo_list_files", "repo_search",
        "runlog_list", "runlog_detail", "runlog_stats", "council_list", "graph_view",
        "selfedit_status", "selfedit_read", "plan_status",
        "status_models", "status_services", "status_overview", "status_build", "log_search",
        "status_catalog", "github_prs", "github_pr_checks",
        "screen_list", "mail_headlines",
        # The voice model's own tools.
        "cost_summary", "list_screens", "local_weather", "daily_brief",
    ), READ),
    **dict.fromkeys((
        "status_subscription",
        "web_search",                # A metered search service.
        "system_status",             # Its "subscription" topic makes the same check.
        "screen_view", "view_screen",  # One vision-model call each.
    ), SPEND),
    **dict.fromkeys((
        "create_note", "update_note", "delete_note",
        "memory_review_resolve", "memory_restore",
        "set_reminder", "complete_reminder", "cancel_reminder",
        "get_due_reminders",         # Marks what it returns as delivered.
        "research_compare_start", "research_save",
        "app_create", "app_write_file", "app_register", "app_build_start",
        "prepare_commit", "commit", "prepare_push",
        "repo_write_file", "repo_commit_write",
        "plan_start", "plan_choose", "plan_adopt",
        "set_voice", "remember", "ui_control", "console_action", "model_route",
        "show_commands", "clear_clipboard",
        "read_clipboard",            # Uses up the one read the user allowed.
        "progress_updates", "follow_up",
    ), WRITE),
    **dict.fromkeys(("push", "app_build_submit", "shared_content"), SEND),
    **dict.fromkeys((
        "selfedit_start", "selfedit_write", "selfedit_finish", "selfedit_verify_appearance",
        "selfedit_revert",
    ), SELF_EDIT),
}

# These run a specialist; what they changed is what the specialist's tools did.
DELEGATING_TOOLS = frozenset({"delegate_task", "hand_off"})


def tool_effect(name: str) -> str:
    return TOOL_EFFECTS.get(name, UNKNOWN)


def may_repeat(names: Iterable[str]) -> bool:
    """Whether a run that called these tools changed nothing, so the request
    can be tried another way without asking. No calls at all counts as yes."""
    return all(tool_effect(name) in (READ, SPEND) for name in names)
