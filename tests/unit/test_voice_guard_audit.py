"""scripts/voice_guard_audit.py: guard events versus the other lines a
plain `grep reply_guard` matches (ROADMAP WS-07, reply-guard evidence).

Every log, database and gaps file here is synthetic and built in tmp_path.
"""

from __future__ import annotations

import ast
import hashlib
import json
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
  a.log:1 2026-09-20 08:00:00,000 reply_guard=log (dated before --since; not counted; in force when the counted lines begin)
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
    assert "Startup-setting lines (mode announced; not guard events): 0\n" in out
    assert ("  only.log:1 2026-09-20 08:00:00,000 reply_guard=correct "
            "(dated before --since; not counted;") in out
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
         "action": "logged", "kind": "refusal", "mode": "?"},
        {"file": "only.log", "line": 2, "timestamp": "2026-09-26 08:00:01",
         "action": "exempt", "kind": "handoff", "mode": "?"},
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
    for path, line, fmt in formats:
        action = fmt.split("action=", 1)[1].split(" ", 1)[0]
        for kind in ("refusal", "handoff"):      # sentence_violation's two kinds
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
    log.write_text("".join(
        f"2026-09-26 09:00:00,000 INFO x: {fmt.replace('%s', 'log').replace('%d', '1')}\n"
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


def test_rotated_log_names_match_the_default_glob_and_sort_live_log_first(tmp_path):
    for name in ("bot.launchd.log.2", "bot.launchd.log", "bot.launchd.log.1", "bot.log"):
        (tmp_path / name).write_text("")
    # The same expression the --logs default uses on REPO / "logs".
    assert [p.name for p in sorted(tmp_path.glob("bot.launchd.log*"))] == [
        "bot.launchd.log", "bot.launchd.log.1", "bot.launchd.log.2"]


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
    assert data["capability_gaps"] == {"count": 1, "kinds": [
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
    assert data["files"][0]["mode_before_since"] == {
        "file": "a.log", "line": 1, "timestamp": "2026-09-20 08:00:00,000", "mode": "log"}
    assert data["files"][1]["mode_before_since"] is None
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
        "action": "logged", "kind": "refusal", "mode": "log"}
    assert len(data["events"]) == 5
    assert all(set(e) == {"file", "line", "timestamp", "action", "kind", "mode"}
               for e in data["events"])


def test_json_carries_no_spoken_or_log_text(fx, capsys):
    for flags in (("--json",), ("--json", "--events", "--reconcile")):
        out = _run(capsys, fx, *flags)
        json.loads(out)
        for secret in LOG_SECRETS + STORED_SECRETS:
            assert secret not in out


# -- read-only ----------------------------------------------------------------

def test_no_flag_writes_to_a_log_the_database_or_anywhere_beside_them(fx, capsys):
    def snapshot() -> dict[str, tuple[str, int]]:
        return {p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
                for p in sorted(fx.iterdir())}

    before = snapshot()
    for flags in ((), ("--events",), ("--reconcile",), ("--json",),
                  ("--events", "--reconcile", "--json")):
        _run(capsys, fx, *flags)
    assert snapshot() == before
    assert sorted(before) == ["a.log", "b.log", "gaps.jsonl", "t.db"]
