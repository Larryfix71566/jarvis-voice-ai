"""scripts/voice_guard_audit.py: guard events versus the other lines a
plain `grep reply_guard` matches (ROADMAP WS-07, reply-guard evidence).

Every log, database and gaps file here is synthetic and built in tmp_path.
"""

from __future__ import annotations

import ast
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from scripts import voice_guard_audit as audit

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "voice_guard_audit.py"
SINCE = "2026-09-25"

# Text that sits on a log line, in the database or in the gaps file and
# must never reach the new listings or the JSON.
LOG_SECRETS = ("TRAILING-SECRET-TEXT", "UNKNOWN-SECRET-TEXT", "SYNTHETIC-SPOKEN-LINE")
STORED_SECRETS = ("SYNTHETIC-DB-SENTENCE", "garage door", "SYNTHETIC-GAP-TEXT")

LOG_A = """\
2026-09-20 08:00:00,000 INFO jarvis.bot.pipeline: voice_workflows enabled=True reply_guard=log
2026-09-20 08:05:00,000 INFO jarvis.bot.voice_guidance: reply_guard action=logged kind=refusal
2026-09-26 09:00:00,100 INFO jarvis.bot.pipeline: voice_workflows enabled=True reply_guard=log
2026-09-26 09:01:00,200 INFO jarvis.bot.voice_guidance: reply_guard action=logged kind=refusal
2026-09-26 09:02:00,300 INFO jarvis.voice_workflows: voice_workflow_injected hook=user name=missing-tool
[09:02:05] MORTIMER: SYNTHETIC-SPOKEN-LINE
reply_guard action=exempt kind=handoff
2026-09-27 10:00:00,000 INFO jarvis.bot.pipeline: voice_workflows enabled=True reply_guard=correct
2026-09-27 10:01:00,000 INFO jarvis.bot.voice_guidance: reply_guard action=suppressed kind=refusal TRAILING-SECRET-TEXT
2026-09-27 10:01:01,000 INFO jarvis.bot.pipeline: reply_guard_correction_deferred_inflight delegations=1
2026-09-27 10:02:00,000 INFO some.module: reply_guard_future_format value=1 UNKNOWN-SECRET-TEXT
2026-09-27 10:03:00,000 INFO jarvis.bot.pipeline: TURN user_end->first_audio = 900ms
"""

LOG_B = """\
2026-09-28 07:00:00,000 INFO jarvis.bot.voice_guidance: reply_guard action=logged kind=handoff
2026-09-28 07:30:00,000 INFO jarvis.bot.pipeline: voice_workflows enabled=False reply_guard=log
2026-09-28 07:31:00,000 INFO jarvis.bot.voice_guidance: reply_guard action=logged kind=refusal
"""

# Captured from the script at 76646189, before any change to it, with the
# fixture above: --since 2026-09-25 --db t.db --logs a.log b.log --gaps gaps.jsonl
DEFAULT_OUTPUT = """\
Assistant turns since 2026-09-25: 2
  spoken refusal/hand-off: 1 (50.0 per 100; pre-plan baseline 3.7)
    #3 2026-09-26 13:01 refusal: I can't open the garage door.
Reply guard (bot log):
  exempt                 handoff  1
  logged                 handoff  1
  logged                 refusal  2
  suppressed             refusal  1
Workflow injections (bot log):
  user    missing-tool                 1
Capability gaps logged: 1
  reply_guard  refusal       -          1
    1x SYNTHETIC-GAP-TEXT
"""
DEFAULT_OUTPUT_SHA256 = "b8efeaf9f7443fe2a81ad346c872a1b9acf55d69438625b20aedaa56331c3873"

EVENTS_BLOCK = """\
Guard events (bot log, file order): 5
  a.log:4 2026-09-26 09:01:00,200 action=logged kind=refusal mode=log
  a.log:7 - action=exempt kind=handoff mode=log
  a.log:9 2026-09-27 10:01:00,000 action=suppressed kind=refusal mode=correct
  b.log:1 2026-09-28 07:00:00,000 action=logged kind=handoff mode=?
  b.log:3 2026-09-28 07:31:00,000 action=logged kind=refusal mode=log
  by announced mode: mode=? 1, mode=correct 1, mode=log 3
"""

RECONCILE_BLOCK = """\
Startup-setting lines (mode announced; not guard events): 3
  a.log:3 2026-09-26 09:00:00,100 reply_guard=log voice_workflows=True
  a.log:8 2026-09-27 10:00:00,000 reply_guard=correct voice_workflows=True
  b.log:2 2026-09-28 07:30:00,000 reply_guard=log voice_workflows=False
Reconciliation (lines containing "reply_guard", since 2026-09-25):
  file   events  startup  deferred  other  sum  before-since
  a.log       3        2         1      1    7             2
  b.log       2        1         0      0    3             0
  total       5        3         1      1   10             2
  (a) guard event lines: 5
  (b) startup-setting lines: 3
  (c) deferred-correction lines: 1
  (d) other lines containing reply_guard: 1 at a.log:11
  sum (a)+(b)+(c)+(d): 10
  dated before --since, not counted above: 2
  all lines containing reply_guard: 12 (what grep -c reply_guard counts over the files read)
Only (a) are guard events: (b) announce the configured mode when a pipeline is built, (c) record a correction note held back during a delegation, and (d) are formats this script does not recognise.
"""


def _make_db(path: Path, rows: list[tuple[int, str, str, str]]) -> Path:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")      # as jarvis/db.py get_conn does
    conn.execute("CREATE TABLE conversations "
                 "(id INTEGER PRIMARY KEY, role TEXT, content TEXT, created_at TEXT)")
    conn.executemany(
        "INSERT INTO conversations (id, role, content, created_at) VALUES (?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def fx(tmp_path):
    (tmp_path / "a.log").write_text(LOG_A)
    (tmp_path / "b.log").write_text(LOG_B)
    _make_db(tmp_path / "t.db", [
        (1, "assistant", "I can't do that. SYNTHETIC-OLD", "2026-09-20 08:05:00"),
        (2, "user", "synthetic question", "2026-09-26 09:00:30"),
        (3, "assistant", "Sure. I can't open the garage door. SYNTHETIC-DB-SENTENCE",
         "2026-09-26 13:01:00"),
        (4, "assistant", "It is three o'clock.", "2026-09-26 13:05:00"),
    ])
    (tmp_path / "gaps.jsonl").write_text(json.dumps({
        "ts": "2026-09-27T14:01:00+00:00", "source": "reply_guard", "kind": "refusal",
        "agent": None, "text": "SYNTHETIC-GAP-TEXT"}) + "\n")
    return tmp_path


def _argv(root: Path, *extra: str, logs: tuple[str, ...] = ("a.log", "b.log")) -> list[str]:
    return ["--since", SINCE, "--db", str(root / "t.db"),
            "--logs", *[str(root / name) for name in logs],
            "--gaps", str(root / "gaps.jsonl"), *extra]


def _run(capsys, root: Path, *extra: str, logs: tuple[str, ...] = ("a.log", "b.log")) -> str:
    assert audit.main(_argv(root, *extra, logs=logs)) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    return captured.out


def _empty_db_run(capsys, tmp_path: Path, log_text: str, *extra: str, since: str = SINCE):
    """A run over one log with an empty database and no gaps file."""
    log = tmp_path / "only.log"
    log.write_text(log_text)
    db = tmp_path / "empty.db"
    if not db.exists():
        _make_db(db, [])
    assert audit.main(["--since", since, "--db", str(db), "--logs", str(log),
                       "--gaps", str(tmp_path / "absent.jsonl"), *extra]) == 0
    return capsys.readouterr().out


# -- default output ---------------------------------------------------------

def test_default_output_is_unchanged(fx, capsys):
    out = _run(capsys, fx)
    assert out == DEFAULT_OUTPUT
    assert hashlib.sha256(out.encode()).hexdigest() == DEFAULT_OUTPUT_SHA256


def test_default_output_is_unchanged_when_run_as_a_script(fx):
    done = subprocess.run([sys.executable, str(SCRIPT), *_argv(fx)],
                          capture_output=True, text=True, cwd=fx, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout == DEFAULT_OUTPUT


def test_log_counts_still_returns_the_two_tallies(fx):
    guard, hooks = audit.log_counts([fx / "a.log", fx / "b.log"], SINCE)
    assert guard == Counter({("logged", "refusal"): 2, ("logged", "handoff"): 1,
                             ("exempt", "handoff"): 1, ("suppressed", "refusal"): 1})
    assert hooks == Counter({("user", "missing-tool"): 1})


# -- --events ---------------------------------------------------------------

def test_events_lists_every_event_after_the_existing_tallies(fx, capsys):
    out = _run(capsys, fx, "--events")
    assert out == DEFAULT_OUTPUT + EVENTS_BLOCK + RECONCILE_BLOCK


def test_event_mode_is_the_most_recent_announcement_in_the_same_file(fx):
    scan = audit.scan_logs([fx / "a.log", fx / "b.log"], SINCE)
    modes = {(e["file"], e["line"]): e["mode"] for e in scan["events"]}
    # a.log:4 follows the counted announcement at a.log:3; a.log:9 follows
    # the switch to correct at a.log:8.
    assert modes[("a.log", 4)] == "log"
    assert modes[("a.log", 9)] == "correct"
    # b.log:1 comes before any announcement in b.log. The mode a.log ended
    # in is not carried across files.
    assert modes[("b.log", 1)] == "?"
    assert modes[("b.log", 3)] == "log"


def test_an_announcement_dated_before_since_still_sets_the_mode(tmp_path, capsys):
    out = _empty_db_run(capsys, tmp_path, (
        "2026-09-20 08:00:00,000 INFO p: voice_workflows enabled=True reply_guard=correct\n"
        "2026-09-26 09:00:00,000 INFO g: reply_guard action=suppressed kind=refusal\n"
    ), "--events")
    assert "  only.log:2 2026-09-26 09:00:00,000 action=suppressed kind=refusal mode=correct\n" in out
    assert ("Startup-setting lines (mode announced; not guard events): 0, plus 1 dated "
            "before --since (not counted; listed because an event takes its mode from them)\n") in out
    assert ("  only.log:1 2026-09-20 08:00:00,000 reply_guard=correct voice_workflows=True "
            "(dated before --since; not counted)\n") in out
    assert "in force when" not in out
    assert "  (b) startup-setting lines: 0\n" in out
    assert "  dated before --since, not counted above: 1\n" in out


# -- --reconcile ------------------------------------------------------------

def test_reconcile_alone_prints_the_block_without_the_event_listing(fx, capsys):
    out = _run(capsys, fx, "--reconcile")
    assert out == DEFAULT_OUTPUT + RECONCILE_BLOCK
    assert "Guard events (" not in out


def test_reconciliation_total_equals_a_naive_substring_count(fx):
    naive = sum(line.count("reply_guard") > 0
                for name in ("a.log", "b.log")
                for line in (fx / name).read_text().splitlines())
    rec = audit.reconciliation(audit.scan_logs([fx / "a.log", fx / "b.log"], SINCE))
    assert naive == 12
    assert rec["all_reply_guard_lines"] == naive
    assert rec["sum"] + rec["excluded_before_since"] == naive
    assert rec["sum"] == (rec["guard_events"] + rec["startup_setting_lines"]
                          + rec["deferred_correction_lines"] + rec["other_reply_guard_lines"])
    assert rec["note"].startswith("Only (a) are guard events")


def test_startup_lines_alone_are_zero_guard_events(tmp_path, capsys):
    """The WS-07 confusion: `grep reply_guard` finds four lines here, and
    not one of them is a guard event."""
    text = (
        "2026-09-26 08:00:00,000 INFO jarvis.bot.pipeline: voice_workflows enabled=True reply_guard=log\n"
        "2026-09-26 12:00:00,000 INFO jarvis.bot.pipeline: voice_workflows enabled=True reply_guard=log\n"
        "2026-09-27 08:00:00,000 INFO jarvis.bot.pipeline: voice_workflows enabled=True reply_guard=log\n"
        "2026-09-27 09:00:00,000 INFO jarvis.bot.pipeline: reply_guard_correction_deferred_inflight delegations=2\n"
    )
    assert sum("reply_guard" in line for line in text.splitlines()) == 4
    out = _empty_db_run(capsys, tmp_path, text, "--events")
    assert "Reply guard (bot log):\nWorkflow injections (bot log):\n" in out   # no tally rows
    assert "Guard events (bot log, file order): 0\n" in out
    assert "by announced mode" not in out
    assert "  (a) guard event lines: 0\n" in out
    assert "  (b) startup-setting lines: 3\n" in out
    assert "  (c) deferred-correction lines: 1\n" in out
    assert "  (d) other lines containing reply_guard: 0\n" in out
    assert "  sum (a)+(b)+(c)+(d): 4\n" in out
    assert "  only.log:1 2026-09-26 08:00:00,000 reply_guard=log voice_workflows=True\n" in out


def test_an_unknown_reply_guard_line_is_counted_and_located(tmp_path, capsys):
    out = _empty_db_run(capsys, tmp_path, (
        "2026-09-26 08:00:00,000 INFO x: reply_guard_future_format value=1 UNKNOWN-SECRET-TEXT\n"
        "2026-09-26 08:00:01,000 INFO x: nothing to see\n"
        "2026-09-26 08:00:02,000 INFO x: reply_guard action= kind=refusal UNKNOWN-SECRET-TEXT\n"
        "reply_guard UNKNOWN-SECRET-TEXT\n"
    ), "--reconcile")
    assert "  (a) guard event lines: 0\n" in out
    assert ("  (d) other lines containing reply_guard: 3 at "
            "only.log:1, only.log:3, only.log:4\n") in out
    assert "UNKNOWN-SECRET-TEXT" not in out
    assert "future_format" not in out


# -- nothing else from a log line is echoed ---------------------------------

def test_no_other_log_text_is_ever_echoed(fx, capsys):
    out = _run(capsys, fx, "--events")
    added = out[len(DEFAULT_OUTPUT):]
    for secret in LOG_SECRETS + STORED_SECRETS:
        assert secret not in added
    # The logger name and level on the event line are not printed either.
    assert "voice_guidance" not in added and "INFO" not in added
    # The default section never printed log text; pin that too.
    for secret in LOG_SECRETS:
        assert secret not in out


def test_event_fields_are_single_words_cut_at_the_first_non_word_character(tmp_path, capsys):
    out = _empty_db_run(capsys, tmp_path, (
        "2026-09-26 08:00:00,000 INFO g: reply_guard action=logged kind=refusal.TRAILING-SECRET-TEXT\n"
        "2026-09-26 08:00:01Z SECRET-PREFIX reply_guard action=exempt kind=handoff\n"
    ), "--events", "--json")
    data = json.loads(out)
    assert data["events"] == [
        {"file": "only.log", "line": 1, "timestamp": "2026-09-26 08:00:00,000",
         "action": "logged", "kind": "refusal", "mode": "?", "mode_conflict": False},
        {"file": "only.log", "line": 2, "timestamp": "2026-09-26 08:00:01",
         "action": "exempt", "kind": "handoff", "mode": "?", "mode_conflict": False},
    ]
    assert "SECRET" not in out


# -- date filter, as it exists ----------------------------------------------

def test_date_filter_applies_only_to_lines_that_start_with_a_date(tmp_path, capsys):
    out = _empty_db_run(capsys, tmp_path, (
        # dated before --since at the start of the line: skipped
        "2026-09-24 23:59:59,999 INFO g: reply_guard action=logged kind=refusal\n"
        "2026-09-01T10:00:00 INFO g: reply_guard action=allowed_after_retry kind=refusal\n"
        "2026-09-01 reply_guard action=exempt_explicit_ask kind=handoff\n"
        # dated on --since: counted
        "2026-09-25 00:00:00,000 INFO g: reply_guard action=logged kind=handoff\n"
        # no date at the start: always counted, whatever --since says
        "reply_guard action=exempt kind=refusal\n"
        "[2026-09-01 10:00:00] reply_guard action=suppressed kind=refusal\n"
        " 2026-09-01 10:00:00 reply_guard action=suppressed_then_delegated kind=handoff\n"
    ), "--json")
    data = json.loads(out)
    assert [(e["line"], e["timestamp"], e["action"]) for e in data["events"]] == [
        (4, "2026-09-25 00:00:00,000", "logged"),
        (5, "-", "exempt"),
        (6, "-", "suppressed"),
        (7, "-", "suppressed_then_delegated"),
    ]
    assert data["reconciliation"]["excluded_before_since"] == 3
    assert data["reconciliation"]["all_reply_guard_lines"] == 7


def test_date_filter_compares_the_date_as_text(tmp_path, capsys):
    text = "2026-09-26 08:00:00,000 INFO g: reply_guard action=logged kind=refusal\n"
    kept = json.loads(_empty_db_run(capsys, tmp_path, text, "--json", since="2026-09-26"))
    dropped = json.loads(_empty_db_run(capsys, tmp_path, text, "--json", since="2026-09-27"))
    assert len(kept["events"]) == 1 and len(dropped["events"]) == 0
    assert dropped["reconciliation"]["excluded_before_since"] == 1


# -- every real format string -----------------------------------------------

LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical"}


def _reply_guard_log_formats() -> list[tuple[str, int, str]]:
    """(path, line, format string) of every logging call in jarvis/ and
    mcp_servers/ whose format string contains "reply_guard"."""
    found = []
    for root in ("jarvis", "mcp_servers"):
        for path in sorted((REPO / root).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if "reply_guard" not in source:
                continue
            for node in ast.walk(ast.parse(source)):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in LOG_METHODS and node.args):
                    continue
                first = node.args[0]
                assert not (isinstance(first, ast.JoinedStr)
                            and "reply_guard" in ast.unparse(first)), (
                    f"{path}:{node.lineno}: f-string reply_guard log line; "
                    "teach scripts/voice_guard_audit.py its format")
                if (isinstance(first, ast.Constant) and isinstance(first.value, str)
                        and "reply_guard" in first.value):
                    found.append((str(path.relative_to(REPO)), node.lineno, first.value))
    return found


def test_every_real_action_format_string_is_matched():
    formats = [(path, line, fmt) for path, line, fmt in _reply_guard_log_formats()
               if fmt.startswith("reply_guard action=")]
    by_file = Counter(path for path, _line, _fmt in formats)
    assert by_file == {"jarvis/bot/voice_guidance.py": 6, "jarvis/agents/supervisor.py": 3}
    assert {fmt for _p, _l, fmt in formats if _p == "jarvis/bot/voice_guidance.py"} == {
        "reply_guard action=suppressed_then_delegated kind=%s",
        "reply_guard action=exempt kind=%s",
        "reply_guard action=exempt_explicit_ask kind=%s",
        "reply_guard action=logged kind=%s",
        "reply_guard action=allowed_after_retry kind=%s",
        "reply_guard action=suppressed kind=%s",
    }
    assert {fmt.split("action=", 1)[1].split(" ", 1)[0] for _p, _l, fmt in formats} == set(
        audit.KNOWN_ACTIONS) == set(audit.LEGAL_MODES)
    for path, line, fmt in formats:
        action = fmt.split("action=", 1)[1].split(" ", 1)[0]
        for kind in audit.REPLY_KINDS:           # sentence_violation's two kinds
            assert kind in ("refusal", "handoff")
            logged = f"2026-09-26 09:00:00,000 INFO jarvis.bot.voice_guidance: {fmt % kind}"
            match = audit.GUARD_RE.search(logged)
            assert match is not None, f"{path}:{line} is not matched: {fmt!r}"
            assert match.groups() == (action, kind)
            assert audit.STARTUP_RE.search(logged) is None
            assert audit.DEFERRED_RE.search(logged) is None


def test_every_reply_guard_log_format_in_the_source_is_a_known_kind(tmp_path):
    formats = _reply_guard_log_formats()
    assert {(path, fmt) for path, _line, fmt in formats
            if not fmt.startswith("reply_guard action=")} == {
        ("jarvis/bot/pipeline.py", "voice_workflows enabled=%s reply_guard=%s"),
        ("jarvis/bot/pipeline.py", "reply_guard_correction_deferred_inflight delegations=%d"),
    }
    log = tmp_path / "formats.log"

    def rendered(fmt: str) -> str:
        if fmt.startswith("reply_guard action="):
            return fmt % "refusal"
        if fmt == "voice_workflows enabled=%s reply_guard=%s":
            return fmt % (True, "log")
        return fmt.replace("%s", "x").replace("%d", "1")

    log.write_text("".join(f"2026-09-26 09:00:00,000 INFO x: {rendered(fmt)}\n"
                           for _path, _line, fmt in formats))
    rec = audit.reconciliation(audit.scan_logs([log], SINCE))
    assert rec["other_reply_guard_lines"] == 0, rec["other_locations"]
    assert rec["guard_events"] == 9
    assert rec["startup_setting_lines"] == 1
    assert rec["deferred_correction_lines"] == 1
    assert rec["sum"] == len(formats) == 11


def test_the_startup_line_can_never_be_a_guard_event():
    for mode in ("off", "log", "correct"):
        line = f"2026-09-26 09:00:00,000 INFO p: voice_workflows enabled=True reply_guard={mode}"
        assert audit.GUARD_RE.search(line) is None
        assert audit.STARTUP_RE.search(line).groups() == ("True", mode)


# -- several files -----------------------------------------------------------

def test_files_are_read_in_the_order_given_with_per_file_and_total_counts(fx):
    forward = audit.scan_logs([fx / "a.log", fx / "b.log"], SINCE)
    backward = audit.scan_logs([fx / "b.log", fx / "a.log"], SINCE)
    assert [(e["file"], e["line"]) for e in forward["events"]] == [
        ("a.log", 4), ("a.log", 7), ("a.log", 9), ("b.log", 1), ("b.log", 3)]
    assert [(e["file"], e["line"]) for e in backward["events"]] == [
        ("b.log", 1), ("b.log", 3), ("a.log", 4), ("a.log", 7), ("a.log", 9)]
    assert [f["file"] for f in backward["files"]] == ["b.log", "a.log"]
    per_file = {f["file"]: f for f in forward["files"]}
    assert per_file["a.log"]["guard_events"] == 3
    assert per_file["a.log"]["startup_setting_lines"] == 2
    assert per_file["a.log"]["deferred_correction_lines"] == 1
    assert per_file["a.log"]["other_reply_guard_lines"] == 1
    assert per_file["a.log"]["excluded_before_since"] == 2
    assert per_file["b.log"]["guard_events"] == 2
    assert per_file["b.log"]["startup_setting_lines"] == 1
    assert audit.reconciliation(forward)["guard_events"] == 5
    # Order changes the listing, never the tallies.
    assert forward["guard"] == backward["guard"]


def test_default_paths_resolve_under_the_repo_and_read_the_live_log_first(
        tmp_path, capsys, monkeypatch):
    (tmp_path / "logs").mkdir()
    (tmp_path / "data").mkdir()
    line = "2026-09-26 09:00:00,000 INFO g: reply_guard action=logged kind=refusal\n"
    for name in ("bot.launchd.log.2", "bot.launchd.log", "bot.launchd.log.1",
                 "bot.log", "admin.launchd.log"):
        (tmp_path / "logs" / name).write_text(line)
    _make_db(tmp_path / "data" / "jarvis.db", [])
    (tmp_path / "logs" / "capability_gaps.jsonl").write_text(json.dumps({
        "ts": "2026-09-27T14:01:00+00:00", "source": "reply_guard", "kind": "refusal",
        "agent": None, "text": "SYNTHETIC-GAP-TEXT"}) + "\n")
    monkeypatch.setattr(audit, "REPO", tmp_path)
    assert audit.main(["--since", SINCE, "--json"]) == 0      # no --db, --logs or --gaps
    data = json.loads(capsys.readouterr().out)
    assert [f["file"] for f in data["files"]] == [
        "bot.launchd.log", "bot.launchd.log.1", "bot.launchd.log.2"]
    assert [e["file"] for e in data["events"]] == [
        "bot.launchd.log", "bot.launchd.log.1", "bot.launchd.log.2"]
    assert data["database"]["assistant_turns"] == 0
    assert data["capability_gaps"]["count"] == 1


def test_a_missing_log_is_skipped_by_default_and_named_in_the_reconciliation(fx, capsys):
    logs = ("a.log", "absent.log", "b.log")
    assert _run(capsys, fx, logs=logs) == DEFAULT_OUTPUT
    out = _run(capsys, fx, "--reconcile", logs=logs)
    assert "  absent.log  (missing; not read)\n" in out
    assert "  total            5        3         1      1   10             2\n" in out


def test_two_files_with_one_name_are_labelled_by_path(tmp_path):
    first, second = tmp_path / "one" / "bot.log", tmp_path / "two" / "bot.log"
    for path in (first, second):
        path.parent.mkdir()
        path.write_text("2026-09-26 09:00:00,000 INFO g: reply_guard action=logged kind=refusal\n")
    scan = audit.scan_logs([first, second], SINCE)
    assert [e["file"] for e in scan["events"]] == [str(first), str(second)]


# -- --json -------------------------------------------------------------------

def test_json_is_one_object_with_the_same_facts(fx, capsys):
    out = _run(capsys, fx, "--json")
    data = json.loads(out)          # one object and nothing else on stdout
    assert data["since"] == SINCE
    assert data["database"] == {
        "assistant_turns": 2, "spoken_violations": 1, "per_100": 50.0,
        "baseline_per_100": 3.7,
        "rows": [{"id": 3, "created": "2026-09-26 13:01", "kind": "refusal"}],
    }
    assert data["guard_tallies"] == [
        {"action": "exempt", "kind": "handoff", "count": 1},
        {"action": "logged", "kind": "handoff", "count": 1},
        {"action": "logged", "kind": "refusal", "count": 2},
        {"action": "suppressed", "kind": "refusal", "count": 1},
    ]
    assert data["workflow_injections"] == [{"hook": "user", "name": "missing-tool", "count": 1}]
    assert data["workflow_injections_unrecognised"] == 0
    assert data["capability_gaps"] == {"count": 1, "unrecognised": 0, "kinds": [
        {"source": "reply_guard", "kind": "refusal", "agent": None, "count": 1}]}
    assert data["first_audio"] is None
    rec = data["reconciliation"]
    assert (rec["guard_events"], rec["startup_setting_lines"],
            rec["deferred_correction_lines"], rec["other_reply_guard_lines"],
            rec["sum"], rec["excluded_before_since"], rec["all_reply_guard_lines"]) == (
        5, 3, 1, 1, 10, 2, 12)
    assert rec["other_locations"] == ["a.log:11"]
    assert rec["note"] == audit.ONLY_EVENTS_SENTENCE
    assert [f["file"] for f in data["files"]] == ["a.log", "b.log"]
    # a.log:1 is dated before --since and no listed event takes its mode from it.
    assert data["files"][0]["announcements_before_since"] == []
    assert data["files"][1]["announcements_before_since"] == []
    assert rec["default_tally_total"] == 5
    assert data["startup_setting_lines"] == [
        {"file": "a.log", "line": 3, "timestamp": "2026-09-26 09:00:00,100",
         "mode": "log", "voice_workflows_enabled": "True"},
        {"file": "a.log", "line": 8, "timestamp": "2026-09-27 10:00:00,000",
         "mode": "correct", "voice_workflows_enabled": "True"},
        {"file": "b.log", "line": 2, "timestamp": "2026-09-28 07:30:00,000",
         "mode": "log", "voice_workflows_enabled": "False"},
    ]
    assert data["events_by_mode"] == {"?": 1, "correct": 1, "log": 3}
    assert data["events"][0] == {
        "file": "a.log", "line": 4, "timestamp": "2026-09-26 09:01:00,200",
        "action": "logged", "kind": "refusal", "mode": "log", "mode_conflict": False}
    assert len(data["events"]) == 5
    assert all(set(e) == {"file", "line", "timestamp", "action", "kind", "mode",
                          "mode_conflict"} for e in data["events"])


def test_json_carries_no_spoken_or_log_text(fx, capsys):
    for flags in (("--json",), ("--json", "--events", "--reconcile")):
        out = _run(capsys, fx, *flags)
        json.loads(out)
        for secret in LOG_SECRETS + STORED_SECRETS:
            assert secret not in out


# -- never modifies its inputs ---------------------------------------------------

def test_inputs_are_never_modified_and_only_sqlite_side_files_may_appear(fx, capsys):
    """The database is in WAL mode, as jarvis/db.py creates it. Opening a WAL
    database read-only lets SQLite create <db>-shm and <db>-wal beside it;
    the script itself changes no byte of the database, the logs or the gaps
    file and creates nothing else."""
    conn = sqlite3.connect(fx / "t.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    inputs = ("a.log", "b.log", "gaps.jsonl", "t.db")
    assert sorted(p.name for p in fx.iterdir()) == sorted(inputs)   # no side files yet

    def snapshot() -> dict[str, tuple[str, int]]:
        return {name: (hashlib.sha256((fx / name).read_bytes()).hexdigest(),
                       (fx / name).stat().st_mtime_ns) for name in inputs}

    before = snapshot()
    for flags in ((), ("--events",), ("--reconcile",), ("--json",),
                  ("--events", "--reconcile", "--json")):
        _run(capsys, fx, *flags)
        assert snapshot() == before
        appeared = {p.name for p in fx.iterdir()} - set(inputs)
        assert appeared <= {"t.db-shm", "t.db-wal"}


# -- carriage returns (F1) -------------------------------------------------------

CR_LOG = (
    b"2026-09-26 09:00:00,000 INFO p: voice_workflows enabled=True reply_guard=log\r\n"
    b"2026-09-26 09:01:00,000 INFO g: progress 10%\rprogress 20%\rdone\n"
    b"2026-09-26 09:02:00,000 INFO g: reply_guard action=logged kind=refusal\r\n"
    b"2026-09-20 09:03:00,000 INFO x: spinner\rreply_guard action=exempt kind=handoff\n"
    b"2026-09-26 09:04:00,000 INFO g: reply_guard action=logged kind=handoff"
    b"\rreply_guard action=suppressed kind=refusal\n"
)
ODD_LOG = CR_LOG + (
    b"2026-09-26 09:05:00,000 INFO g: reply_guard action=mystery kind=refusal\n"
    + "2026-09-26 09:06:00,000 INFO g: reply_guard action=logged kind=refusal\u00e9\n".encode()
)
# Printed by the script at 76646189 for ODD_LOG with an empty database and
# no gaps file. It read a bare carriage return as a line end and tallied
# every action=/kind= pair, known or not; the default output still does.
ODD_DEFAULT_OUTPUT = """\
Assistant turns since 2026-09-25: 0
  spoken refusal/hand-off: 0 (0.0 per 100; pre-plan baseline 3.7)
Reply guard (bot log):
  exempt                 handoff  1
  logged                 handoff  1
  logged                 refusal  1
  logged                 refusal\u00e9 1
  mystery                refusal  1
  suppressed             refusal  1
Workflow injections (bot log):
Capability gaps logged: 0
"""


def _lines_split_on_newline_only(data: bytes) -> list[bytes]:
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    return lines


def _located(scan: dict) -> list[int]:
    """Line numbers the script reports for one file, all buckets."""
    return sorted([e["line"] for e in scan["events"]]
                  + [s["line"] for s in scan["startup"]]
                  + [o["line"] for o in scan["other"]])


def _write_bytes_log(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_a_bare_carriage_return_does_not_split_a_line(tmp_path):
    log = _write_bytes_log(tmp_path, "cr.log", CR_LOG)
    lines = _lines_split_on_newline_only(CR_LOG)
    numbered = [n for n, line in enumerate(lines, 1) if b"reply_guard" in line]
    assert len(lines) == 5 and numbered == [1, 3, 4, 5]

    scan = audit.scan_logs([log], "2026-09-01")          # no line is dated before this
    rec = audit.reconciliation(scan)
    assert rec["all_reply_guard_lines"] == rec["sum"] == len(numbered) == 4
    assert _located(scan) == numbered
    assert [(e["line"], e["action"], e["kind"]) for e in scan["events"]] == [
        (3, "logged", "refusal"), (4, "exempt", "handoff"), (5, "logged", "handoff")]
    assert [(s["line"], s["mode"]) for s in scan["startup"]] == [(1, "log")]

    # With the usual --since, line 4 is dated before it and leaves the sum,
    # not the total.
    rec = audit.reconciliation(audit.scan_logs([log], SINCE))
    assert (rec["sum"], rec["excluded_before_since"], rec["all_reply_guard_lines"]) == (3, 1, 4)

    grep = shutil.which("grep")
    if grep:
        count = subprocess.run([grep, "-c", "reply_guard", str(log)],
                               capture_output=True, text=True).stdout.strip()
        assert int(count) == rec["all_reply_guard_lines"]
        found = subprocess.run([grep, "-n", "reply_guard", str(log)],
                               capture_output=True).stdout.split(b"\n")
        assert [int(row.split(b":", 1)[0]) for row in found if row] == numbered


def test_crlf_line_endings_keep_one_line_per_line(tmp_path):
    data = LOG_B.replace("\n", "\r\n").encode()
    crlf = _write_bytes_log(tmp_path, "crlf.log", data)
    plain = _write_bytes_log(tmp_path, "plain.log", LOG_B.encode())
    lines = _lines_split_on_newline_only(data)
    numbered = [n for n, line in enumerate(lines, 1) if b"reply_guard" in line]
    with_crlf, without = audit.scan_logs([crlf], SINCE), audit.scan_logs([plain], SINCE)
    assert _located(with_crlf) == numbered == [1, 2, 3]
    assert audit.reconciliation(with_crlf)["all_reply_guard_lines"] == len(numbered)
    strip = lambda rows: [{k: v for k, v in row.items() if k != "file"} for row in rows]  # noqa: E731
    assert strip(with_crlf["events"]) == strip(without["events"])
    assert strip(with_crlf["startup"]) == strip(without["startup"])
    assert with_crlf["guard"] == without["guard"]


def test_default_output_on_carriage_returns_and_unknown_words_is_what_the_old_script_printed(
        tmp_path, capsys):
    log = _write_bytes_log(tmp_path, "odd.log", ODD_LOG)
    db = _make_db(tmp_path / "empty.db", [])
    argv = ["--since", SINCE, "--db", str(db), "--logs", str(log),
            "--gaps", str(tmp_path / "absent.jsonl")]
    assert audit.main(argv) == 0
    assert capsys.readouterr().out == ODD_DEFAULT_OUTPUT

    # The listing, the reconciliation and the JSON read lines as grep does
    # and keep only known words, so they can differ from those tallies; the
    # reconciliation says so.
    assert audit.main(argv + ["--events"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(ODD_DEFAULT_OUTPUT)
    added = out[len(ODD_DEFAULT_OUTPUT):]
    assert "  odd.log:3 2026-09-26 09:02:00,000 action=logged kind=refusal mode=log\n" in added
    assert "  odd.log:5 2026-09-26 09:04:00,000 action=logged kind=handoff mode=log\n" in added
    assert "Guard events (bot log, file order): 2\n" in added
    assert "  (d) other lines containing reply_guard: 2 at odd.log:6, odd.log:7\n" in added
    assert "  dated before --since, not counted above: 1\n" in added
    assert "  all lines containing reply_guard: 6 " in added
    assert '  note: the "Reply guard (bot log)" tallies above total 6' in added
    assert "mystery" not in added and "\u00e9" not in added and "suppressed" not in added

    assert audit.main(argv + ["--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["guard_tallies"] == [
        {"action": "logged", "kind": "handoff", "count": 1},
        {"action": "logged", "kind": "refusal", "count": 1}]
    assert data["reconciliation"]["default_tally_total"] == 6
    assert data["reconciliation"]["guard_events"] == 2
    assert "mystery" not in json.dumps(data, ensure_ascii=False)
    assert "\u00e9" not in json.dumps(data, ensure_ascii=False)


# -- before---since announcements (F3, F8) ----------------------------------------

def test_every_before_since_announcement_an_event_uses_is_listed(tmp_path, capsys):
    text = (
        "2026-09-20 08:00:00,000 INFO p: voice_workflows enabled=True reply_guard=correct\n"
        "reply_guard action=suppressed kind=refusal\n"                 # undated: counted
        "2026-09-21 08:00:00,000 INFO p: voice_workflows enabled=True reply_guard=log\n"
        "2026-09-22 08:00:00,000 INFO p: voice_workflows enabled=True reply_guard=correct\n"
        "2026-09-23 08:00:00,000 INFO p: voice_workflows enabled=False reply_guard=log\n"
        "2026-09-26 09:00:00,000 INFO g: reply_guard action=logged kind=refusal\n"
    )
    out = _empty_db_run(capsys, tmp_path, text, "--events")
    assert "  only.log:2 - action=suppressed kind=refusal mode=correct\n" in out
    assert "  only.log:6 2026-09-26 09:00:00,000 action=logged kind=refusal mode=log\n" in out
    assert ("Startup-setting lines (mode announced; not guard events): 0, plus 2 dated "
            "before --since (not counted; listed because an event takes its mode from them)\n"
            "  only.log:1 2026-09-20 08:00:00,000 reply_guard=correct voice_workflows=True "
            "(dated before --since; not counted)\n"
            "  only.log:5 2026-09-23 08:00:00,000 reply_guard=log voice_workflows=False "
            "(dated before --since; not counted)\n"
            "Reconciliation (") in out
    assert "in force when" not in out
    assert "only.log:3 " not in out and "only.log:4 " not in out     # no event uses them

    data = json.loads(_empty_db_run(capsys, tmp_path, text, "--json"))
    assert [(a["line"], a["mode"], a["voice_workflows_enabled"])
            for a in data["files"][0]["announcements_before_since"]] == [
        (1, "correct", "True"), (5, "log", "False")]
    assert data["startup_setting_lines"] == []
    assert data["reconciliation"]["startup_setting_lines"] == 0
    assert data["reconciliation"]["excluded_before_since"] == 4


def test_startup_header_count_matches_its_rows_and_rows_follow_file_order(tmp_path, capsys):
    first = tmp_path / "z-first.log"
    second = tmp_path / "a-second.log"
    first.write_text(
        "2026-09-20 08:00:00,000 INFO p: voice_workflows enabled=True reply_guard=correct\n"
        "reply_guard action=suppressed kind=refusal\n"
        "2026-09-26 08:00:00,000 INFO p: voice_workflows enabled=True reply_guard=log\n"
        "2026-09-27 08:00:00,000 INFO p: voice_workflows enabled=True reply_guard=log\n")
    second.write_text(
        "2026-09-28 08:00:00,000 INFO p: voice_workflows enabled=True reply_guard=correct\n")
    db = _make_db(tmp_path / "empty.db", [])
    assert audit.main(["--since", SINCE, "--db", str(db), "--logs", str(first), str(second),
                       "--gaps", str(tmp_path / "absent.jsonl"), "--reconcile"]) == 0
    out = capsys.readouterr().out
    block = out[out.index("Startup-setting lines"):out.index("Reconciliation (")].splitlines()
    assert block[0] == ("Startup-setting lines (mode announced; not guard events): 3, plus 1 "
                        "dated before --since (not counted; listed because an event takes its "
                        "mode from them)")
    rows = block[1:]
    assert [row.split()[0] for row in rows] == [
        "z-first.log:1", "z-first.log:3", "z-first.log:4", "a-second.log:1"]
    counted = [row for row in rows if "not counted" not in row]
    assert len(counted) == 3 and len(rows) - len(counted) == 1
    assert "  (b) startup-setting lines: 3\n" in out


# -- known words only (F5) ---------------------------------------------------------

def test_unknown_long_or_non_ascii_words_go_to_other_and_are_never_echoed(tmp_path, capsys):
    text = (
        "2026-09-26 09:00:00,000 INFO g: reply_guard action=logged kind=refusal\u00e9\n"
        f"2026-09-26 09:00:01,000 INFO g: reply_guard action={'a' * 5000} kind=refusal\n"
        "2026-09-26 09:00:02,000 INFO p: voice_workflows enabled=Maybe reply_guard=log\n"
        "2026-09-26 09:00:03,000 INFO p: voice_workflows enabled=True reply_guard=verbose\n"
        "2026-09-26 09:00:04,000 INFO g: reply_guard action=logged kind=refusal\n"
    )
    out = _empty_db_run(capsys, tmp_path, text, "--events")
    added = out[out.index("Guard events ("):]
    for word in ("\u00e9", "aaaa", "Maybe", "verbose"):
        assert word not in added
    assert max(len(row) for row in added.splitlines()) < 300
    assert "Guard events (bot log, file order): 1\n" in added
    # The two malformed announcements set no mode.
    assert "  only.log:5 2026-09-26 09:00:04,000 action=logged kind=refusal mode=?\n" in added
    assert ("  (d) other lines containing reply_guard: 4 at "
            "only.log:1, only.log:2, only.log:3, only.log:4\n") in added
    assert "  (b) startup-setting lines: 0\n" in added

    raw = _empty_db_run(capsys, tmp_path, text, "--json")
    assert len(raw) < 5000
    data = json.loads(raw)
    flat = json.dumps(data, ensure_ascii=False)
    for word in ("\u00e9", "aaaa", "Maybe", "verbose"):
        assert word not in flat
    assert data["guard_tallies"] == [{"action": "logged", "kind": "refusal", "count": 1}]
    assert {e["action"] for e in data["events"]} <= set(audit.KNOWN_ACTIONS)
    assert {e["kind"] for e in data["events"]} <= set(audit.REPLY_KINDS)


def test_the_timestamp_is_ascii_digits_only_and_capped(tmp_path, capsys):
    text = (
        # full-width digits throughout: no stamp is shown
        "\uff12\uff10\uff12\uff16-\uff10\uff19-\uff12\uff16 \uff10\uff19:\uff10\uff10:"
        "\uff10\uff10 INFO g: reply_guard action=logged kind=refusal\n"
        # ASCII date, full-width time: the date alone
        "2026-09-26 \uff10\uff19:\uff10\uff10:\uff10\uff10 INFO g: reply_guard action=logged kind=refusal\n"
        # Arabic-Indic digits in the fraction: cut before it
        "2026-09-26 09:00:00,\u0661\u0662\u0663 INFO g: reply_guard action=logged kind=refusal\n"
        # a very long fraction: capped
        f"2026-09-26 09:00:00,{'1234567890' * 50} INFO g: reply_guard action=logged kind=refusal\n"
    )
    data = json.loads(_empty_db_run(capsys, tmp_path, text, "--json"))
    stamps = [e["timestamp"] for e in data["events"]]
    assert stamps == ["-", "2026-09-26", "2026-09-26 09:00:00", "2026-09-26 09:00:00,123456"]
    assert all(stamp.isascii() and len(stamp) <= audit.STAMP_MAX_CHARS for stamp in stamps)
    out = _empty_db_run(capsys, tmp_path, text, "--events")
    assert out[out.index("Guard events ("):].isascii()


def test_json_keeps_only_plain_words_from_the_gaps_file_and_injection_lines(tmp_path, capsys):
    log = tmp_path / "only.log"
    log.write_text(
        "2026-09-26 09:00:00,000 INFO v: voice_workflow_injected hook=user name=missing-tool\n"
        "2026-09-26 09:00:01,000 INFO v: voice_workflow_injected hook=user name=caf\u00e9\n"
        f"2026-09-26 09:00:02,000 INFO v: voice_workflow_injected hook=user name={'n' * 500}\n")
    gaps = tmp_path / "gaps.jsonl"
    gaps.write_text(
        json.dumps({"ts": "2026-09-27T00:00:00+00:00", "source": "reply_guard",
                    "kind": "refusal", "agent": None, "text": "SYNTHETIC-GAP-TEXT"}) + "\n"
        + json.dumps({"ts": "2026-09-27T00:00:01+00:00", "source": "free text SECRET-SOURCE",
                      "kind": "refusal", "agent": "x", "text": "SYNTHETIC-GAP-TEXT"}) + "\n")
    db = _make_db(tmp_path / "empty.db", [])
    assert audit.main(["--since", SINCE, "--db", str(db), "--logs", str(log),
                       "--gaps", str(gaps), "--json"]) == 0
    raw = capsys.readouterr().out
    data = json.loads(raw)
    assert data["workflow_injections"] == [{"hook": "user", "name": "missing-tool", "count": 1}]
    assert data["workflow_injections_unrecognised"] == 2
    assert data["capability_gaps"] == {"count": 2, "unrecognised": 1, "kinds": [
        {"source": "reply_guard", "kind": "refusal", "agent": None, "count": 1}]}
    assert "SECRET" not in raw and "caf" not in raw and "nnnn" not in raw


# -- impossible action and mode pairs (F12) ------------------------------------------

def test_an_action_the_guard_cannot_write_under_the_announced_mode_is_flagged(tmp_path, capsys):
    stamp = "2026-09-26 09:00:00,000 INFO"
    text = "".join(f"{stamp} {body}\n" for body in (
        "g: reply_guard action=logged kind=refusal",                         # 1  mode=?
        "p: voice_workflows enabled=True reply_guard=off",                   # 2
        "g: reply_guard action=exempt kind=refusal",                         # 3  !mode
        "p: voice_workflows enabled=True reply_guard=log",                   # 4
        "g: reply_guard action=logged kind=refusal",                         # 5
        "g: reply_guard action=exempt kind=handoff",                         # 6
        "g: reply_guard action=exempt_explicit_ask kind=handoff",            # 7
        "g: reply_guard action=suppressed kind=refusal",                     # 8  !mode
        "g: reply_guard action=allowed_after_retry kind=refusal",            # 9  !mode
        "g: reply_guard action=suppressed_then_delegated kind=handoff",      # 10 !mode
        "p: voice_workflows enabled=True reply_guard=correct",               # 11
        "g: reply_guard action=logged kind=refusal",                         # 12 !mode
        "g: reply_guard action=suppressed kind=refusal",                     # 13
        "g: reply_guard action=allowed_after_retry kind=refusal",            # 14
        "g: reply_guard action=suppressed_then_delegated kind=handoff",      # 15
        "g: reply_guard action=exempt kind=refusal",                         # 16
        "g: reply_guard action=exempt_explicit_ask kind=handoff",            # 17
    ))
    data = json.loads(_empty_db_run(capsys, tmp_path, text, "--json"))
    assert [e["line"] for e in data["events"] if e["mode_conflict"]] == [3, 8, 9, 10, 12]
    assert data["reconciliation"]["mode_conflicts"] == 5

    out = _empty_db_run(capsys, tmp_path, text, "--events")
    listing = out[out.index("Guard events ("):out.index("Startup-setting lines")].splitlines()
    flagged = [row.split()[0] for row in listing if row.endswith(" !mode")]
    assert flagged == [f"only.log:{n}" for n in (3, 8, 9, 10, 12)]
    assert f"  only.log:3 {stamp[:23]} action=exempt kind=refusal mode=off !mode" in listing
    assert f"  only.log:1 {stamp[:23]} action=logged kind=refusal mode=?" in listing
    assert sum(row.startswith("  !mode: 5 of these events") for row in listing) == 1


def test_no_marker_or_explanation_when_every_pair_is_possible(fx, capsys):
    assert "!mode" not in _run(capsys, fx, "--events")
    assert json.loads(_run(capsys, fx, "--json"))["reconciliation"]["mode_conflicts"] == 0


def test_legal_modes_follow_the_branches_in_the_guard_source():
    """LEGAL_MODES is read off _should_suppress and Orchestrator.chat. If
    the order of those branches changes, re-derive it."""
    assert audit.LEGAL_MODES == {
        "exempt": ("log", "correct"), "exempt_explicit_ask": ("log", "correct"),
        "logged": ("log",), "suppressed": ("correct",),
        "allowed_after_retry": ("correct",), "suppressed_then_delegated": ("correct",)}
    assert set(audit.GUARD_MODES) == {"off", "log", "correct"}
    guidance = (REPO / "jarvis/bot/voice_guidance.py").read_text(encoding="utf-8")
    body = guidance[guidance.index("def _should_suppress"):guidance.index("def _request_correction")]
    order = [body.index(marker) for marker in (
        '"reply_guard action=exempt kind=%s"',
        '"reply_guard action=exempt_explicit_ask kind=%s"',
        'if self._mode == "log":',
        '"reply_guard action=logged kind=%s"',
        '"reply_guard action=allowed_after_retry kind=%s"',
        '"reply_guard action=suppressed kind=%s"')]
    assert order == sorted(order)
    assert 'if self._mode == "off" or direction != FrameDirection.DOWNSTREAM:' in guidance
    supervisor = (REPO / "jarvis/agents/supervisor.py").read_text(encoding="utf-8")
    order = [supervisor.index(marker) for marker in (
        'if self._guard_mode != "off" and not is_capability_question(user_text):',
        'if violations and self._guard_mode == "log":',
        '"reply_guard action=logged kind=%s"',
        "elif violations:",
        '"reply_guard action=suppressed kind=%s"',
        '"reply_guard action=allowed_after_retry kind=%s"')]
    assert order == sorted(order)


# -- documentation (F4, F10, F2) ------------------------------------------------------

def test_docstring_names_every_echoed_field_and_the_side_file_caveat():
    doc = " ".join(audit.__doc__.split())
    for word in ("action", "kind", "mode", "voice_workflows enabled value"):
        assert word in doc
    assert "-shm" in doc and "-wal" in doc
    assert "Never modifies the database, the logs or the gaps file." in doc
    assert "Read-only." not in audit.__doc__


def test_help_carries_the_privacy_reconciliation_and_side_file_notes(capsys):
    with pytest.raises(SystemExit) as stop:
        audit.main(["--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "grep -c reply_guard" in text
    assert "Only (a) are guard events" in text
    assert "no other text from a log line" in text
    assert "Never modifies the database, the logs or the gaps file." in text
    assert "-shm" in text and "-wal" in text
    assert "omits the stored sentences and gap texts" in text
    assert "always includes the events and the reconciliation" in text


def _conversations_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE conversations (id INTEGER PRIMARY KEY, role TEXT, "
                 "content TEXT, created_at TEXT)")
    conn.execute("INSERT INTO conversations (role, content, created_at) "
                 "VALUES ('assistant', 'Hello there.', '2026-12-01 10:00:00')")
    conn.commit()
    conn.close()


@pytest.mark.parametrize("name", ["a#b.db", "a?mode=rwc&x.db", "a%23b.db", "a b.db"])
def test_a_database_path_with_uri_characters_is_opened_as_that_file(tmp_path, name):
    db = tmp_path / name
    _conversations_db(db)
    before = sorted(p.name for p in tmp_path.iterdir())
    total, hits = audit.spoken_violations(db, "2026-01-01")
    assert (total, hits) == (1, [])
    assert sorted(p.name for p in tmp_path.iterdir()) == before


@pytest.mark.parametrize("name", ["new#x.db", "new.db?mode=rwc&x"])
def test_a_missing_database_is_an_error_and_creates_nothing(tmp_path, name):
    with pytest.raises(sqlite3.OperationalError):
        audit.spoken_violations(tmp_path / name, "2026-01-01")
    assert list(tmp_path.iterdir()) == []


def test_the_audit_connection_itself_refuses_a_write(tmp_path, monkeypatch):
    db = tmp_path / "j#k.db"
    _conversations_db(db)
    real = sqlite3.connect
    refused = []

    class Spy:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, *args):
            return self._conn.execute(*args)

        def close(self):
            try:
                self._conn.execute("DELETE FROM conversations")
            except sqlite3.OperationalError as exc:
                refused.append(str(exc))
            self._conn.close()

    monkeypatch.setattr(audit.sqlite3, "connect", lambda *a, **k: Spy(real(*a, **k)))
    audit.spoken_violations(db, "2026-01-01")
    assert len(refused) == 1 and "readonly" in refused[0]


# -- lines to read by hand ----------------------------------------------------

EVENT = "2026-09-26 09:01:00,000 INFO x: reply_guard action=logged kind=refusal"
OLD_EVENT = "2026-09-20 09:01:00,000 INFO x: reply_guard action=logged kind=refusal"
PLAIN = "2026-09-26 09:01:00,000 INFO x: something else"


def _byte_log(tmp_path: Path, *lines: str) -> Path:
    return _write_bytes_log(tmp_path, "only.log", "".join(f"{x}\n" for x in lines).encode())


@pytest.mark.parametrize("joint", ["\r", " "])
def test_a_second_record_on_one_line_is_located(fx, capsys, joint):
    log = _byte_log(fx, EVENT + joint + EVENT, EVENT)
    out = _run(capsys, fx, "--reconcile", logs=(log.name,))
    assert "  note: read these lines in the log: only.log:1. " in out
    assert "  all lines containing reply_guard: 2 " in out      # still grep's count
    data = json.loads(_run(capsys, fx, "--json", logs=(log.name,)))
    assert data["reconciliation"]["check_by_hand"] == ["only.log:1"]


def test_opposite_differences_that_cancel_in_the_tallies_are_located(tmp_path):
    # Line 1 hides a new event behind an old date; line 2 gives an old event
    # a new date. The two readings then agree on the total, so the
    # comparison of tallies says nothing.
    log = _byte_log(tmp_path, OLD_EVENT + "\r" + EVENT, PLAIN + "\r" + OLD_EVENT)
    rec = audit.reconciliation(audit.scan_logs([log], SINCE))
    assert rec["default_tallies_match_events"] is True
    assert rec["check_by_hand"] == ["only.log:1", "only.log:2"]


def test_ordinary_and_crlf_lines_are_not_listed(fx, capsys):
    assert "read these lines" not in _run(capsys, fx, "--events")
    log = _write_bytes_log(fx, "crlf.log", LOG_B.replace("\n", "\r\n").encode())
    data = json.loads(_run(capsys, fx, "--json", logs=("a.log", log.name)))
    assert data["reconciliation"]["check_by_hand"] == []


# -- inputs that cannot be read -----------------------------------------------

def _refused(capsys, argv: list[str]) -> str:
    assert audit.main(argv) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("voice_guard_audit: ") and captured.err.count("\n") == 1
    return captured.err


@pytest.mark.parametrize("extra", [(), ("--events",), ("--json",)])
def test_a_missing_database_is_one_line_and_exit_2(fx, capsys, extra):
    (fx / "t.db").unlink()
    before = sorted(p.name for p in fx.iterdir())
    assert "no database at " in _refused(capsys, _argv(fx, *extra))
    assert sorted(p.name for p in fx.iterdir()) == before


@pytest.mark.parametrize("flag", ["--db", "--logs", "--gaps"])
def test_a_directory_in_place_of_a_file_is_one_line_and_exit_2(fx, capsys, flag):
    folder = fx / "folder"
    folder.mkdir()
    argv = _argv(fx)
    argv[argv.index(flag) + 1] = str(folder)
    assert f"{folder} is not a file" in _refused(capsys, argv)


def test_a_file_that_is_not_the_bots_database_is_one_line_and_exit_2(fx, capsys):
    (fx / "t.db").write_text("not a database, but long enough to be read as one " * 20)
    assert "cannot read the database" in _refused(capsys, _argv(fx))
    (fx / "t.db").unlink()
    sqlite3.connect(fx / "t.db").close()
    assert "no such table: conversations" in _refused(capsys, _argv(fx))
