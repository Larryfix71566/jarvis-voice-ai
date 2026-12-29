#!/usr/bin/env python3
"""Voice guard audit — MORTIMER_VOICE_WORKFLOWS_PLAN.md §7 T4/T5.

Never modifies the database, the logs or the gaps file. SQLite itself may
create `-shm` and `-wal` files beside a WAL-mode database when it is
opened read-only. Answers three questions for a period:
  1. How many assistant turns that reached Larry still contain a refusal or
     hand-off sentence (conversations table, same detector as the guard)?
  2. What did the hooks and the guard do (bot log lines)?
  3. Which capability gaps were logged (logs/capability_gaps.jsonl)?

Usage (repo root):
    python scripts/voice_guard_audit.py --since 2026-09-25
    python scripts/voice_guard_audit.py --since 2026-09-25 --turn-lines-after 1234

--turn-lines-after N: only "TURN user_end->first_audio" lines after the
first N such lines in logs/bot.launchd.log count toward the latency
median (record N with `grep -c "TURN user_end->first_audio"
logs/bot.launchd.log` just before the acceptance session).

Without one of the flags below the output is unchanged. All three read
the same single pass over the logs:
    --events     after the tallies, list every guard event (file, line,
                 timestamp, action, kind, announced mode), the
                 startup-setting lines and the reconciliation block
    --reconcile  the startup-setting lines and the reconciliation block
    --json       the same facts as one JSON object and nothing else; it
                 always includes the events and the reconciliation

A plain `grep reply_guard` on the bot log also matches lines that are
not guard events. The reconciliation block counts each kind of line so
its total can be checked against `grep -c reply_guard`.

What the listing, the reconciliation and the JSON echo from a log line:
the file name, the line number, the timestamp at the start of the line
(ASCII digits and separators, at most 26 characters), and four words the
bot itself wrote, each only when it is one of the known values: action,
kind, mode and the voice_workflows enabled value (True or False). No
other text from a log line is echoed. A `reply_guard` line with any other
word in one of those places is counted under (d) and located by file and
line only. --json also omits the stored sentences and gap texts that the
default text output prints, and keeps a word from the gaps file or a
workflow-injection line only when it is a plain ASCII identifier.

The default tallies ("Reply guard (bot log)") are not held to the
known-values rule: they print every action= kind= pair as they always
have, and they read a bare carriage return as a line end, as Python's
text mode does. The listing, the reconciliation and the JSON end a line
only at a newline, as grep does, so their line numbers are grep's. When
the two disagree the reconciliation says so. Each line is put in one
bucket by its first match and dated by its start. A line that holds
"reply_guard" more than once, or a carriage return before its end, can
therefore hide or misdate a record; the reconciliation lists those lines
by file and line, whatever their date.

Every input is read before anything is printed. Each of these ends in one
line on stderr, nothing on stdout and exit code 2:
  - a missing database, one that does not open within 30 seconds, or one with
    a stored reply that is not text
  - an input that cannot be read, or that is not a file (--logs and --gaps
    also take a pipe or /dev/stdin, once each, and wait for its writer)
  - a file that disappears or is replaced before it is opened, or that ends
    before the size it had at the start of the run
A log or gaps file may grow during the run, and may be renamed once it is
open. One that is not there at the start is skipped. This is not a snapshot:
a file cut short and then refilled past its old size is not noticed.

A gaps record ends at a newline only. It counts when it is a JSON object
whose "ts" is an ISO date, or date and time, not before --since in UTC (a
time with no offset is taken as UTC). Lines that are not a JSON object, and
objects without such a "ts", are left out and their numbers reported; blank
lines and earlier records are not. Texts are grouped by their first 120
characters. A latency of more than seven digits is left out and reported.

--logs takes file paths (default: logs/bot.launchd.log*, sorted by name).
Files are read in the order given; the announced mode is tracked per file.
An event is marked `!mode` when the guard cannot write its action under
the mode announced before it in the same file.
"""

from __future__ import annotations

import argparse
import builtins
import json
import os
import re
import sqlite3
import stat
import statistics
import sys
import threading
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import IO

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from jarvis.voice_workflows import GUARD_MODES, REPLY_KINDS, reply_violations  # noqa: E402

# Pre-plan corpus, 2026-08-12 .. 2026-09-24 (plan §1): 75 of 2,013
# assistant turns contained a refusal or hand-off sentence.
BASELINE_PER_100 = 75 / 2013 * 100
BASELINE_FIRST_AUDIO_P50_MS = 969

# The logging calls with a literal format string, in jarvis/ and
# mcp_servers/ (next at 76646189), that put the substring "reply_guard"
# into a log line. tests/unit/test_voice_guard_audit.py re-reads those
# calls and fails if one appears that would land in bucket (d). It sees
# only `logger.<level>("literal", ...)`; any other way of writing such a
# line is not checked and is counted under (d).
#
# (a) guard events, one per sentence the guard judged -> GUARD_RE
#   jarvis/bot/voice_guidance.py:226  "reply_guard action=suppressed_then_delegated kind=%s"
#   jarvis/bot/voice_guidance.py:259  "reply_guard action=exempt kind=%s"
#   jarvis/bot/voice_guidance.py:262  "reply_guard action=exempt_explicit_ask kind=%s"
#   jarvis/bot/voice_guidance.py:265  "reply_guard action=logged kind=%s"
#   jarvis/bot/voice_guidance.py:268  "reply_guard action=allowed_after_retry kind=%s"
#   jarvis/bot/voice_guidance.py:276  "reply_guard action=suppressed kind=%s"
#   jarvis/agents/supervisor.py:243   "reply_guard action=logged kind=%s"
#   jarvis/agents/supervisor.py:246   "reply_guard action=suppressed kind=%s"
#   jarvis/agents/supervisor.py:255   "reply_guard action=allowed_after_retry kind=%s"
# (b) the mode announced each time a pipeline is built -> STARTUP_RE
#   jarvis/bot/pipeline.py:2255       "voice_workflows enabled=%s reply_guard=%s"
# (c) a correction note held back during a delegation -> DEFERRED_RE
#   jarvis/bot/pipeline.py:2238       "reply_guard_correction_deferred_inflight delegations=%d"
GUARD_RE = re.compile(r"reply_guard action=(\w+) kind=(\w+)")
STARTUP_RE = re.compile(r"voice_workflows enabled=(\w+) reply_guard=(\w+)")
DEFERRED_RE = re.compile(r"reply_guard_correction_deferred_inflight delegations=[0-9]+")
GUARD_SUBSTRING = "reply_guard"
HOOK_RE = re.compile(r"voice_workflow_injected hook=(\w+) name=([\w-]+)")
TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]")
TURN_RE = re.compile(r"TURN user_end->first_audio = (\d+)ms")

# The only words the listing, the reconciliation and the JSON echo from a
# log line. The actions are the six names in the nine (a) format strings
# above; kinds and modes come from jarvis/voice_workflows.py (REPLY_KINDS,
# GUARD_MODES); the enabled value is str(bool).
KNOWN_ACTIONS = ("allowed_after_retry", "exempt", "exempt_explicit_ask", "logged",
                 "suppressed", "suppressed_then_delegated")
KNOWN_ENABLED = ("True", "False")
KNOWN_HOOKS = ("user", "result")
# The stamp shown in the listings: logging's asctime ("2026-09-26
# 09:01:00,200") or the same with "T" or ".". ASCII digits and separators
# only, and never longer than STAMP_MAX_CHARS.
STAMP_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:[,.][0-9]{1,6})?")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(?=[ T])")
STAMP_MAX_CHARS = 26
MINUTE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}")
SAFE_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
GAP_TS_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ](?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,6})?)?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?)?")
LATENCY_MAX_DIGITS = 7      # under three hours, in milliseconds
UNKNOWN_MODE = "?"

# The modes under which the guard can write each action:
#   jarvis/bot/voice_guidance.py:191      mode "off" passes every frame through; no event
#   jarvis/bot/voice_guidance.py:258-263  exempt and exempt_explicit_ask return before the
#                                         mode is read: log or correct
#   jarvis/bot/voice_guidance.py:264-266  logged, then return, only when the mode is "log"
#   jarvis/bot/voice_guidance.py:267-276  allowed_after_retry and suppressed are past that
#                                         return: correct only
#   jarvis/bot/voice_guidance.py:222-226  suppressed_then_delegated needs the suppression
#                                         set at line 275: correct only
#   jarvis/agents/supervisor.py:232       the guard is skipped when the mode is "off"
#   jarvis/agents/supervisor.py:242-243   logged only when the mode is "log"
#   jarvis/agents/supervisor.py:244-255   suppressed and allowed_after_retry otherwise
LEGAL_MODES = {
    "exempt": ("log", "correct"),
    "exempt_explicit_ask": ("log", "correct"),
    "logged": ("log",),
    "suppressed": ("correct",),
    "allowed_after_retry": ("correct",),
    "suppressed_then_delegated": ("correct",),
}
MODE_CONFLICT_MARK = "!mode"
ONLY_EVENTS_SENTENCE = (
    "Only (a) are guard events: (b) announce the configured mode when a "
    "pipeline is built, (c) record a correction note held back during a "
    "delegation, and (d) are formats this script does not recognise."
)
HELP_NOTES = """\
Never modifies the database, the logs or the gaps file. SQLite itself may
create -shm and -wal files beside a WAL-mode database when it is opened
read-only.

Reconciliation (--events, --reconcile, --json): a plain grep for
reply_guard also matches lines that are not guard events. The block counts
(a) guard event lines, (b) startup-setting lines, (c) deferred-correction
lines and (d) other lines containing reply_guard, their sum, the lines
dated before --since, and the grand total, which is what
grep -c reply_guard counts over the files read. """ + ONLY_EVENTS_SENTENCE + """

Privacy: the listing, the reconciliation and the JSON echo the file name,
the line number, the timestamp at the start of the line, and the action,
kind, mode and voice_workflows enabled value when each is a known value;
no other text from a log line. --json also omits the stored sentences and
gap texts. The default text output still prints the stored sentences, the
gap texts and every action/kind pair, as it always has.
"""


DB_OPEN_LIMIT_S = 30.0
NOT_LOOKED: Mapping[Path, os.stat_result] = MappingProxyType({})


def spoken_violations(db: Path, since: str, opened: Callable[[], None] = lambda: None
                      ) -> tuple[int, list[tuple[int, str, str, str]]]:
    """`opened` is called once the database is open."""
    # as_uri() percent-escapes the path. Unescaped, a "#" or "?" in it cut
    # off or replaced "?mode=ro", and the open became read-write-create.
    conn = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    opened()
    rows = conn.execute(
        "SELECT id, created_at, content FROM conversations "
        "WHERE role = 'assistant' AND created_at >= ? ORDER BY id", (since,)
    ).fetchall()
    conn.close()
    hits = []
    for row_id, created, content in rows:
        if not isinstance(created, str) or not isinstance(content, (str, type(None))):
            raise InputError(f"cannot read the database {db}: a stored reply is not text")
        for sentence, kind in reply_violations(content or ""):
            hits.append((row_id, created[:16], kind, sentence))
            break
    return len(rows), hits


def _spoken_violations_in_time(db: Path, since: str) -> tuple[int, list]:
    """spoken_violations, given up on when the database does not open in time.

    input_error refuses a database that is not a regular file, but a pipe can
    take its place after that check, and SQLite then waits inside open(), where
    neither a signal nor its own timeout ends the wait. So the read runs in a
    daemon thread, which cannot keep the process alive. Only the opening has a
    limit: a long query on an open database is never cut off.
    """
    result: list = []
    failure: list[BaseException] = []
    ready = threading.Event()

    def read() -> None:
        try:
            result.append(spoken_violations(db, since, ready.set))
        except BaseException as exc:  # noqa: BLE001 - raised again below
            failure.append(exc)
        finally:
            ready.set()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    if not ready.wait(DB_OPEN_LIMIT_S):
        raise InputError(f"cannot read the database {db}: it did not open within "
                         f"{DB_OPEN_LIMIT_S:g} seconds")
    reader.join()
    if failure:
        raise failure[0]
    return result[0]


def _stamp(line: str) -> str:
    """The timestamp exactly as it starts the line, a bare date, or "-"."""
    m = STAMP_RE.match(line) or DATE_RE.match(line)
    return m.group(0) if m else "-"


def _labels(paths: list[Path]) -> list[str]:
    """File names; the path as given where two files share a name."""
    names = Counter(p.name for p in paths)
    return [p.name if names[p.name] == 1 else str(p) for p in paths]


def _safe_word(value: object) -> str | None:
    """`value` when it is a short plain ASCII identifier, else None."""
    return value if isinstance(value, str) and SAFE_WORD_RE.fullmatch(value) else None


def _default_pieces(line: str) -> list[str]:
    """`line` as the default tallies have always read it.

    They read the logs in Python's text mode, which also ends a line at a
    bare carriage return. The files are now read with newline="\\n", so
    that reading is rebuilt here for the tallies alone.
    """
    if "\r" not in line:
        return [line]
    body = line[:-1] if line.endswith("\n") else line
    if body.endswith("\r"):
        body = body[:-1]
    return body.split("\r")


def _tally_default(piece: str, since: str, guard: Counter, hooks: Counter) -> None:
    """The default tallies, exactly as before: any action/kind pair counts."""
    ts = TS_RE.match(piece)
    if ts and ts.group(1) < since:
        return
    m = GUARD_RE.search(piece)
    if m:
        guard[(m.group(1), m.group(2))] += 1
        return
    m = HOOK_RE.search(piece)
    if m:
        hooks[(m.group(1), m.group(2))] += 1


def _classify(line: str) -> tuple:
    """Which of the four buckets a line containing "reply_guard" is in.

    ("event", action, kind), ("startup", enabled, mode), ("deferred",) or
    ("other",). A word outside the known values makes the line "other".
    """
    m = GUARD_RE.search(line)
    if m:
        if m.group(1) in KNOWN_ACTIONS and m.group(2) in REPLY_KINDS:
            return ("event", m.group(1), m.group(2))
        return ("other",)
    m = STARTUP_RE.search(line)
    if m:
        if m.group(1) in KNOWN_ENABLED and m.group(2) in GUARD_MODES:
            return ("startup", m.group(1), m.group(2))
        return ("other",)
    if DEFERRED_RE.search(line):
        return ("deferred",)
    return ("other",)


class InputError(Exception):
    """An input that cannot be read; the text is the line for stderr."""


@contextmanager
def _reading(path: Path) -> Iterator[None]:
    """Turn a failure to open or read `path`, however late, into InputError."""
    try:
        yield
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc.strerror or exc}") from exc


def _look(path: Path) -> os.stat_result | None:
    """What is at `path`, or None when nothing is. Any other failure to look is
    raised; Path.exists() hides or raises it depending on the Python version."""
    try:
        return path.stat()
    except FileNotFoundError:
        return None


def _skip(path: Path, start: Mapping[Path, os.stat_result]) -> bool:
    """Whether to skip `path` as missing. `start` holds the inputs that were
    there at the start of the run; one of those is never just missing."""
    if _look(path) is not None:
        return False
    if path in start:
        raise InputError(f"{path} disappeared before it was read")
    return True


def _open_text(path: Path, extra_flags: int, **how) -> IO[str]:
    return open(path, opener=lambda name, flags: os.open(name, flags | extra_flags), **how)


@contextmanager
def _whole(path: Path, start: Mapping[Path, os.stat_result], **how) -> Iterator[IO[str]]:
    """`path` open for reading, checked to be the input seen at the start and,
    for a regular file, to have given at least the bytes it held then. More is
    fine: the bot appends to its live log. A pipe has no size to hold it to.
    """
    with _reading(path):
        before = start.get(path) or path.stat()
        regular = stat.S_ISREG(before.st_mode)
        # Without O_NONBLOCK, a pipe put in a file's place would be waited for.
        with _open_text(path, os.O_NONBLOCK if regular else 0, **how) as fh:
            now = os.fstat(fh.fileno())
            if not os.path.samestat(before, now):
                raise InputError(f"{path} was replaced before it was read; run again")
            first = os.lseek(fh.fileno(), 0, os.SEEK_CUR) if regular else 0
            yield fh
            if regular:
                # The descriptor's own position: at the end, all that was read.
                read = os.lseek(fh.fileno(), 0, os.SEEK_CUR) - first
                size = max(before.st_size, now.st_size)
                if read < size:
                    raise InputError(f"{path} ended early: {read} of {size} bytes "
                                     "could be read; run again")


def scan_logs(log_paths: list[Path], since: str,
              start: Mapping[Path, os.stat_result] = NOT_LOOKED) -> dict:
    """One pass over the logs, in the order given; nothing is written.

    A line ends at "\\n" only, so line numbers and counts are grep's. The
    date filter is the one the tallies have always used: a line that
    starts YYYY-MM-DD and is dated before `since` is skipped; a line with
    no date at its start is always counted. A skipped startup-setting
    line still sets the mode for the events after it, and is kept when an
    event takes its mode from it.
    """
    guard, hooks = Counter(), Counter()
    events: list[dict] = []
    startup: list[dict] = []
    other: list[dict] = []
    files: list[dict] = []
    by_hand: list[str] = []                 # file:line, counted or before `since`
    startup_rows: list[list[dict]] = []     # per file: counted and kept rows, by line
    for path, label in zip(log_paths, _labels(log_paths)):
        with _reading(path):
            skip = _skip(path, start)
        if skip:
            files.append({"file": label, "missing": True})
            startup_rows.append([])
            continue
        counts = {"guard_events": 0, "startup_setting_lines": 0,
                  "deferred_correction_lines": 0, "other_reply_guard_lines": 0,
                  "excluded_before_since": 0}
        mode = UNKNOWN_MODE
        source = None       # the before-`since` announcement `mode` came from, if any
        kept: list[dict] = []
        rows: list[dict] = []
        with _whole(path, start, errors="replace", newline="\n") as fh:
            for number, line in enumerate(fh, 1):
                pieces = _default_pieces(line)
                for piece in pieces:
                    _tally_default(piece, since, guard, hooks)
                if GUARD_SUBSTRING not in line:
                    continue
                if len(pieces) > 1 or line.count(GUARD_SUBSTRING) > 1:
                    by_hand.append(f"{label}:{number}")
                found = _classify(line)
                ts = TS_RE.match(line)
                if ts and ts.group(1) < since:
                    counts["excluded_before_since"] += 1
                    if found[0] == "startup":
                        mode = found[2]
                        source = {"file": label, "line": number, "timestamp": _stamp(line),
                                  "mode": mode, "voice_workflows_enabled": found[1]}
                    continue
                if found[0] == "event":
                    counts["guard_events"] += 1
                    events.append({
                        "file": label, "line": number, "timestamp": _stamp(line),
                        "action": found[1], "kind": found[2], "mode": mode,
                        "mode_conflict": (mode != UNKNOWN_MODE
                                          and mode not in LEGAL_MODES[found[1]])})
                    if source is not None and all(source is not k for k in kept):
                        kept.append(source)
                        rows.append(dict(source, counted=False))
                elif found[0] == "startup":
                    mode, source = found[2], None
                    counts["startup_setting_lines"] += 1
                    row = {"file": label, "line": number, "timestamp": _stamp(line),
                           "mode": mode, "voice_workflows_enabled": found[1]}
                    startup.append(row)
                    rows.append(dict(row, counted=True))
                elif found[0] == "deferred":
                    counts["deferred_correction_lines"] += 1
                else:
                    counts["other_reply_guard_lines"] += 1
                    other.append({"file": label, "line": number})
        entry = {"file": label, "missing": False}
        entry.update(counts)
        entry["announcements_before_since"] = kept
        files.append(entry)
        startup_rows.append(sorted(rows, key=lambda r: r["line"]))
    return {"guard": guard, "hooks": hooks, "events": events, "startup": startup,
            "other": other, "files": files, "startup_rows": startup_rows,
            "by_hand": by_hand}


def log_counts(log_paths: list[Path], since: str) -> tuple[Counter, Counter]:
    scan = scan_logs(log_paths, since)
    return scan["guard"], scan["hooks"]


RECONCILE_KEYS = ("guard_events", "startup_setting_lines",
                  "deferred_correction_lines", "other_reply_guard_lines")


def event_tallies(scan: dict) -> Counter:
    return Counter((e["action"], e["kind"]) for e in scan["events"])


def reconciliation(scan: dict) -> dict:
    present = [f for f in scan["files"] if not f["missing"]]
    out = {key: sum(f[key] for f in present) for key in RECONCILE_KEYS}
    out["sum"] = sum(out[key] for key in RECONCILE_KEYS)
    out["excluded_before_since"] = sum(f["excluded_before_since"] for f in present)
    out["all_reply_guard_lines"] = out["sum"] + out["excluded_before_since"]
    out["other_locations"] = [f"{o['file']}:{o['line']}" for o in scan["other"]]
    out["check_by_hand"] = list(scan["by_hand"])
    out["mode_conflicts"] = sum(e["mode_conflict"] for e in scan["events"])
    out["default_tally_total"] = sum(scan["guard"].values())
    out["default_tallies_match_events"] = scan["guard"] == event_tallies(scan)
    out["note"] = ONLY_EVENTS_SENTENCE
    return out


def events_by_mode(scan: dict) -> dict:
    return dict(sorted(Counter(e["mode"] for e in scan["events"]).items()))


def render_events(scan: dict) -> list[str]:
    lines = [f"Guard events (bot log, file order): {len(scan['events'])}"]
    for e in scan["events"]:
        mark = f" {MODE_CONFLICT_MARK}" if e["mode_conflict"] else ""
        lines.append(f"  {e['file']}:{e['line']} {e['timestamp']} "
                     f"action={e['action']} kind={e['kind']} mode={e['mode']}{mark}")
    by_mode = events_by_mode(scan)
    if by_mode:
        lines.append("  by announced mode: "
                     + ", ".join(f"mode={m} {n}" for m, n in by_mode.items()))
    conflicts = sum(e["mode_conflict"] for e in scan["events"])
    if conflicts:
        lines.append(f"  {MODE_CONFLICT_MARK}: {conflicts} of these events carry an action "
                     f"the guard does not write under the mode announced before them in "
                     f"the same file (LEGAL_MODES in this script).")
    return lines


def render_reconciliation(scan: dict, since: str) -> list[str]:
    rec = reconciliation(scan)
    kept = sum(not row["counted"] for rows in scan["startup_rows"] for row in rows)
    extra = (f", plus {kept} dated before --since (not counted; listed because an "
             f"event takes its mode from them)") if kept else ""
    lines = [f"Startup-setting lines (mode announced; not guard events): "
             f"{len(scan['startup'])}{extra}"]
    for rows in scan["startup_rows"]:       # per file, in the order the files were given
        for row in rows:
            tail = "" if row["counted"] else " (dated before --since; not counted)"
            lines.append(f"  {row['file']}:{row['line']} {row['timestamp']} "
                         f"reply_guard={row['mode']} "
                         f"voice_workflows={row['voice_workflows_enabled']}{tail}")
    lines.append(f'Reconciliation (lines containing "reply_guard", since {since}):')
    width = max([len("total")] + [len(f["file"]) for f in scan["files"]])
    lines.append(f"  {'file':<{width}}  events  startup  deferred  other  sum  before-since")
    for f in scan["files"]:
        if f["missing"]:
            lines.append(f"  {f['file']:<{width}}  (missing; not read)")
            continue
        total = sum(f[key] for key in RECONCILE_KEYS)
        lines.append(f"  {f['file']:<{width}}  {f['guard_events']:>6}  "
                     f"{f['startup_setting_lines']:>7}  {f['deferred_correction_lines']:>8}  "
                     f"{f['other_reply_guard_lines']:>5}  {total:>3}  "
                     f"{f['excluded_before_since']:>12}")
    lines.append(f"  {'total':<{width}}  {rec['guard_events']:>6}  "
                 f"{rec['startup_setting_lines']:>7}  {rec['deferred_correction_lines']:>8}  "
                 f"{rec['other_reply_guard_lines']:>5}  {rec['sum']:>3}  "
                 f"{rec['excluded_before_since']:>12}")
    lines.append(f"  (a) guard event lines: {rec['guard_events']}")
    lines.append(f"  (b) startup-setting lines: {rec['startup_setting_lines']}")
    lines.append(f"  (c) deferred-correction lines: {rec['deferred_correction_lines']}")
    where = f" at {', '.join(rec['other_locations'])}" if rec["other_locations"] else ""
    lines.append(f"  (d) other lines containing reply_guard: "
                 f"{rec['other_reply_guard_lines']}{where}")
    lines.append(f"  sum (a)+(b)+(c)+(d): {rec['sum']}")
    lines.append(f"  dated before --since, not counted above: {rec['excluded_before_since']}")
    lines.append(f"  all lines containing reply_guard: {rec['all_reply_guard_lines']} "
                 f"(what grep -c reply_guard counts over the files read)")
    if not rec["default_tallies_match_events"]:
        lines.append(f'  note: the "Reply guard (bot log)" tallies above total '
                     f"{rec['default_tally_total']} and differ from (a): they count every "
                     f"action/kind pair, known or not, and read a bare carriage return as "
                     f"a line end, as they always have.")
    if rec["check_by_hand"]:
        lines.append(f"  note: read these lines in the log: {', '.join(rec['check_by_hand'])}. "
                     f"Each holds reply_guard more than once or a carriage return before "
                     f"its end, and only its first match and first date are used.")
    lines.append(ONLY_EVENTS_SENTENCE)
    return lines


def _json_int(digits: str) -> int | str:
    """A JSON integer; its digits as text when Python refuses to convert it."""
    try:
        return int(digits)
    except ValueError:
        return digits


def _not_json(name: str) -> None:
    """NaN and Infinity, which Python reads although JSON has no such values."""
    raise ValueError(name)


def _gap_date(ts: object) -> str | None:
    """The UTC date of a gap record's "ts", or None when it is not a valid one."""
    if not isinstance(ts, str) or not GAP_TS_RE.fullmatch(ts):
        return None
    try:
        when = datetime.fromisoformat(ts)
        if when.tzinfo is not None:
            when = when.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    return when.date().isoformat()


def _gap_record(line: str) -> tuple[str | None, tuple, str] | None:
    """(date, (source, kind, agent), text) of one line, or None when it is
    not a JSON object that can be read."""
    try:
        rec = json.loads(line, parse_int=_json_int, parse_constant=_not_json)
        if not isinstance(rec, dict):
            return None
        # A list or object cannot be part of a Counter key; its text can.
        key = tuple(str(v) if isinstance(v, (list, dict)) else v
                    for v in (rec.get("source"), rec.get("kind"), rec.get("agent")))
        return _gap_date(rec.get("ts")), key, " ".join(str(rec.get("text", "")).split())[:120]
    except (ValueError, RecursionError):
        return None


def read_gaps(path: Path, since: str,
              start: Mapping[Path, os.stat_result] = NOT_LOOKED) -> dict:
    """The gaps file's count, kinds and texts, and what was left out."""
    gaps = {"count": 0, "kinds": Counter(), "texts": Counter(),
            "skipped": {"not_a_json_object": 0, "no_valid_timestamp": 0}}
    with _reading(path):
        if _skip(path, start):
            return gaps
        # Split at "\n" only: a JSON string may hold U+2028 or U+0085 as is.
        with _whole(path, start, encoding="utf-8", errors="replace", newline="\n") as fh:
            for line in fh:
                if not line.strip(" \t\r\n"):
                    continue
                record = _gap_record(line)
                if record is None:
                    gaps["skipped"]["not_a_json_object"] += 1
                    continue
                date, key, text = record
                if date is None:
                    gaps["skipped"]["no_valid_timestamp"] += 1
                elif date >= since:
                    gaps["count"] += 1
                    gaps["kinds"][key] += 1
                    gaps["texts"][text] += 1
    return gaps


def _top_texts(texts: Counter) -> list[str]:
    return [f"{n}x {t}" for t, n in texts.most_common(10)]


def gap_summary(path: Path, since: str) -> tuple[int, Counter, list[str]]:
    gaps = read_gaps(path, since)
    return gaps["count"], gaps["kinds"], _top_texts(gaps["texts"])


def read_first_audio(log: Path, after: int,
                     start: Mapping[Path, os.stat_result] = NOT_LOOKED) -> dict:
    """Latency lines after the first `after`: how many, their median, and how
    many were left out because the number cannot be a latency."""
    values, seen, left_out = [], 0, 0
    with _reading(log):
        skip = _skip(log, start)
    if not skip:
        with _whole(log, start, errors="replace") as fh:
            for line in fh:
                m = TURN_RE.search(line)
                if not m:
                    continue
                seen += 1
                if seen <= after:
                    continue
                if len(m.group(1)) > LATENCY_MAX_DIGITS:
                    left_out += 1
                else:
                    values.append(int(m.group(1)))
    return {"n": len(values), "p50_ms": statistics.median(values) if values else None,
            "left_out": left_out}


def first_audio_p50(log: Path, after: int) -> tuple[int, float | None]:
    audio = read_first_audio(log, after)
    return audio["n"], audio["p50_ms"]


def input_error(db: Path, logs: list[Path], gaps: Path) -> str | None:
    """Why the inputs cannot be used, or None, from their type alone: nothing
    is opened, because opening a pipe here would block or use it up. A missing
    log or gaps file is not an error: both have always been skipped."""
    pipes = []
    for path in (db, *logs, gaps):
        try:
            found = _look(path)
        except OSError as exc:
            return f"cannot read {path}: {exc.strerror or exc}"
        if found is None:
            if path is db:
                return f"no database at {db}; name it with --db"
        elif stat.S_ISFIFO(found.st_mode) and path is not db:
            if any(os.path.samestat(found, pipe) for pipe in pipes):
                return f"{path} is a pipe that is named twice; it can be read only once"
            pipes.append(found)
        elif not stat.S_ISREG(found.st_mode):
            return f"{path} is not a file"
    return None


def _since(text: str) -> str:
    """--since: a real date, written YYYY-MM-DD, because dates are compared as text."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2026-09-25")
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a real date") from None
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], epilog=HELP_NOTES,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", required=True, type=_since, help="YYYY-MM-DD (UTC for the database)")
    ap.add_argument("--db", type=Path, default=REPO / "data" / "jarvis.db")
    ap.add_argument("--logs", type=Path, nargs="*",
                    default=sorted((REPO / "logs").glob("bot.launchd.log*")))
    ap.add_argument("--gaps", type=Path, default=REPO / "logs" / "capability_gaps.jsonl")
    ap.add_argument("--turn-lines-after", type=int, default=None)
    ap.add_argument("--events", action="store_true",
                    help="also list every guard event, the startup-setting lines "
                         "and the reconciliation block")
    ap.add_argument("--reconcile", action="store_true",
                    help="also print the startup-setting lines and the "
                         "reconciliation block")
    ap.add_argument("--json", action="store_true",
                    help="print one JSON object and nothing else; it always includes "
                         "the events and the reconciliation and omits the stored "
                         "sentences and gap texts")
    args = ap.parse_args(argv)

    def print(*values: object) -> None:      # --json prints one object, at the end
        if not args.json:
            # A lone surrogate, which a JSON string can carry, cannot be encoded.
            builtins.print(*(str(v).encode("utf-8", "replace").decode() for v in values))

    # Read everything first: a failure part-way must not leave half a report.
    live_log = REPO / "logs" / "bot.launchd.log"
    logs_read = [*args.logs] if args.turn_lines_after is None else [*args.logs, live_log]
    audio, problem = None, None
    try:
        start = {}                  # what was there at the start, before any reading
        for path in (args.db, *logs_read, args.gaps):
            with _reading(path):
                found = _look(path)
            if found is not None:
                start[path] = found
        problem = input_error(args.db, logs_read, args.gaps)
        if problem is None:
            total, hits = _spoken_violations_in_time(args.db, args.since)
            with _reading(args.db):
                if not os.path.samestat(start[args.db], args.db.stat()):
                    raise InputError(f"{args.db} was replaced before it was read; run again")
            scan = scan_logs(args.logs, args.since, start)
            gaps = read_gaps(args.gaps, args.since, start)
            if args.turn_lines_after is not None:
                audio = read_first_audio(live_log, args.turn_lines_after, start)
    except sqlite3.Error as exc:
        problem = f"cannot read the database {args.db}: {exc}"
    except InputError as exc:
        problem = str(exc)
    if problem is not None:
        builtins.print(f"voice_guard_audit: {problem}", file=sys.stderr)
        return 2
    rate = (len(hits) / total * 100) if total else 0.0
    print(f"Assistant turns since {args.since}: {total}")
    print(f"  spoken refusal/hand-off: {len(hits)} ({rate:.1f} per 100; "
          f"pre-plan baseline {BASELINE_PER_100:.1f})")
    for row_id, created, kind, sentence in hits[:25]:
        print(f"    #{row_id} {created} {kind}: {sentence[:110]}")

    guard, hooks = scan["guard"], scan["hooks"]
    print("Reply guard (bot log):")
    for (action, kind), n in sorted(guard.items()):
        print(f"  {action:<22} {kind:<8} {n}")
    print("Workflow injections (bot log):")
    for (hook, name), n in sorted(hooks.items()):
        print(f"  {hook:<7} {name:<28} {n}")

    n_gaps, kinds, skipped = gaps["count"], gaps["kinds"], gaps["skipped"]
    print(f"Capability gaps logged: {n_gaps}")
    for (source, kind, agent), n in kinds.most_common():
        print(f"  {source or '-':<12} {kind or '-':<13} {agent or '-':<10} {n}")
    for line in _top_texts(gaps["texts"]):
        print(f"    {line}")
    if any(skipped.values()):
        print(f"  note: left out {skipped['not_a_json_object']} line(s) that are not a JSON "
              f"object and {skipped['no_valid_timestamp']} record(s) without a valid ts")

    first_audio = None
    if audio is not None:
        p50 = audio["p50_ms"]
        shown = f"{p50:.0f} ms" if p50 is not None else "n/a"
        print(f"user_end->first_audio: n={audio['n']} p50={shown} "
              f"(pre-plan p50 {BASELINE_FIRST_AUDIO_P50_MS} ms; gate {BASELINE_FIRST_AUDIO_P50_MS + 150} ms)")
        if audio["left_out"]:
            print(f"  note: left out {audio['left_out']} line(s) whose number cannot be a latency")
        first_audio = {"lines_after": args.turn_lines_after, **audio}

    if args.events:
        for line in render_events(scan):
            print(line)
    if args.events or args.reconcile:
        for line in render_reconciliation(scan, args.since):
            print(line)

    if args.json:
        # No sentence, gap text or log text: ids, times, counts and known
        # or plainly-shaped words only.
        injections, injections_odd = [], 0
        for (hook, name), n in sorted(hooks.items()):
            if hook in KNOWN_HOOKS and _safe_word(name):
                injections.append({"hook": hook, "name": name, "count": n})
            else:
                injections_odd += n
        gap_kinds, gaps_odd = [], 0
        for (source, kind, agent), n in kinds.most_common():
            if _safe_word(source) and _safe_word(kind) and (agent is None or _safe_word(agent)):
                gap_kinds.append({"source": source, "kind": kind, "agent": agent, "count": n})
            else:
                gaps_odd += n
        builtins.print(json.dumps({
            "since": args.since,
            "database": {
                "assistant_turns": total,
                "spoken_violations": len(hits),
                "per_100": round(rate, 1),
                "baseline_per_100": round(BASELINE_PER_100, 1),
                "rows": [{"id": row_id if isinstance(row_id, int) else None,
                          "created": created if MINUTE_RE.fullmatch(str(created)) else None,
                          "kind": kind if kind in REPLY_KINDS else None}
                         for row_id, created, kind, _sentence in hits],
            },
            "guard_tallies": [{"action": action, "kind": kind, "count": n}
                              for (action, kind), n in sorted(event_tallies(scan).items())],
            "workflow_injections": injections,
            "workflow_injections_unrecognised": injections_odd,
            "capability_gaps": {"count": n_gaps, "unrecognised": gaps_odd, "kinds": gap_kinds},
            "capability_gaps_skipped": skipped,
            "first_audio": first_audio,
            "files": scan["files"],
            "reconciliation": reconciliation(scan),
            "startup_setting_lines": scan["startup"],
            "events_by_mode": events_by_mode(scan),
            "events": scan["events"],
        }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
