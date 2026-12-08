#!/usr/bin/env python3
"""Voice guard audit — MORTIMER_VOICE_WORKFLOWS_PLAN.md §7 T4/T5.

Read-only. Answers three questions for a period:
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
    --reconcile  the reconciliation block and startup-setting lines only
    --json       the same facts as one JSON object and nothing else

A plain `grep reply_guard` on the bot log also matches lines that are
not guard events. The reconciliation block counts each kind so its sum
can be checked against that grep. The listings print only the file name,
the line number, the timestamp at the start of the line and the fields
the guard itself wrote (action, kind, mode); no other text from a log
line is echoed. --json also leaves out the sentences and gap texts that
the default text output prints from the database and the gaps file.

--logs takes file paths (default: logs/bot.launchd.log*, sorted by name).
Files are read in the order given; the announced mode is tracked per file.
"""

from __future__ import annotations

import argparse
import builtins
import json
import re
import sqlite3
import statistics
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from jarvis.voice_workflows import reply_violations  # noqa: E402

# Pre-plan corpus, 2026-08-12 .. 2026-09-24 (plan §1): 75 of 2,013
# assistant turns contained a refusal or hand-off sentence.
BASELINE_PER_100 = 75 / 2013 * 100
BASELINE_FIRST_AUDIO_P50_MS = 969

# Every logging format string in the source (next at 76646189) that puts
# the substring "reply_guard" into a log line. tests/unit/
# test_voice_guard_audit.py re-reads the source and fails if one appears
# that none of the three patterns below matches.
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
DEFERRED_RE = re.compile(r"reply_guard_correction_deferred_inflight delegations=\d+")
GUARD_SUBSTRING = "reply_guard"
HOOK_RE = re.compile(r"voice_workflow_injected hook=(\w+) name=([\w-]+)")
TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]")
# The stamp shown in the listings: logging's asctime ("2026-09-26
# 09:01:00,200") or the same with "T" or ".". Digits and separators only.
STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[,.]\d{1,6})?")
TURN_RE = re.compile(r"TURN user_end->first_audio = (\d+)ms")
UNKNOWN_MODE = "?"
ONLY_EVENTS_SENTENCE = (
    "Only (a) are guard events: (b) announce the configured mode when a "
    "pipeline is built, (c) record a correction note held back during a "
    "delegation, and (d) are formats this script does not recognise."
)


def spoken_violations(db: Path, since: str) -> tuple[int, list[tuple[int, str, str, str]]]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = conn.execute(
        "SELECT id, created_at, content FROM conversations "
        "WHERE role = 'assistant' AND created_at >= ? ORDER BY id", (since,)
    ).fetchall()
    conn.close()
    hits = []
    for row_id, created, content in rows:
        for sentence, kind in reply_violations(content or ""):
            hits.append((row_id, created[:16], kind, sentence))
            break
    return len(rows), hits


def _stamp(line: str) -> str:
    """The timestamp exactly as it starts the line, a bare date, or "-"."""
    m = STAMP_RE.match(line)
    if m:
        return m.group(0)
    m = TS_RE.match(line)
    return m.group(1) if m else "-"


def _labels(paths: list[Path]) -> list[str]:
    """File names; the path as given where two files share a name."""
    names = Counter(p.name for p in paths)
    return [p.name if names[p.name] == 1 else str(p) for p in paths]


def scan_logs(log_paths: list[Path], since: str) -> dict:
    """One read-only pass over the logs, in the order given.

    The date filter is the one the tallies have always used: a line that
    starts YYYY-MM-DD and is dated before `since` is skipped; a line with
    no date at its start is always counted. A skipped startup-setting
    line still sets the mode in force for the events after it.
    """
    guard, hooks = Counter(), Counter()
    events: list[dict] = []
    startup: list[dict] = []
    other: list[dict] = []
    files: list[dict] = []
    for path, label in zip(log_paths, _labels(log_paths)):
        if not path.exists():
            files.append({"file": label, "missing": True})
            continue
        counts = {"guard_events": 0, "startup_setting_lines": 0,
                  "deferred_correction_lines": 0, "other_reply_guard_lines": 0,
                  "excluded_before_since": 0}
        mode = UNKNOWN_MODE
        carried = None      # last startup-setting line dated before `since`
        with path.open(errors="replace") as fh:
            for number, line in enumerate(fh, 1):
                ts = TS_RE.match(line)
                if ts and ts.group(1) < since:
                    if GUARD_SUBSTRING in line:
                        counts["excluded_before_since"] += 1
                        m = None if GUARD_RE.search(line) else STARTUP_RE.search(line)
                        if m:
                            mode = m.group(2)
                            carried = {"file": label, "line": number,
                                       "timestamp": _stamp(line), "mode": mode}
                    continue
                m = GUARD_RE.search(line)
                if m:
                    guard[(m.group(1), m.group(2))] += 1
                    counts["guard_events"] += 1
                    events.append({"file": label, "line": number,
                                   "timestamp": _stamp(line),
                                   "action": m.group(1), "kind": m.group(2),
                                   "mode": mode})
                    continue
                m = HOOK_RE.search(line)
                if m:
                    hooks[(m.group(1), m.group(2))] += 1
                if GUARD_SUBSTRING not in line:
                    continue
                m = STARTUP_RE.search(line)
                if m:
                    mode = m.group(2)
                    counts["startup_setting_lines"] += 1
                    startup.append({"file": label, "line": number,
                                    "timestamp": _stamp(line), "mode": mode,
                                    "voice_workflows_enabled": m.group(1)})
                elif DEFERRED_RE.search(line):
                    counts["deferred_correction_lines"] += 1
                else:
                    counts["other_reply_guard_lines"] += 1
                    other.append({"file": label, "line": number})
        entry = {"file": label, "missing": False}
        entry.update(counts)
        entry["mode_before_since"] = carried
        files.append(entry)
    return {"guard": guard, "hooks": hooks, "events": events,
            "startup": startup, "other": other, "files": files}


def log_counts(log_paths: list[Path], since: str) -> tuple[Counter, Counter]:
    scan = scan_logs(log_paths, since)
    return scan["guard"], scan["hooks"]


RECONCILE_KEYS = ("guard_events", "startup_setting_lines",
                  "deferred_correction_lines", "other_reply_guard_lines")


def reconciliation(scan: dict) -> dict:
    present = [f for f in scan["files"] if not f["missing"]]
    out = {key: sum(f[key] for f in present) for key in RECONCILE_KEYS}
    out["sum"] = sum(out[key] for key in RECONCILE_KEYS)
    out["excluded_before_since"] = sum(f["excluded_before_since"] for f in present)
    out["all_reply_guard_lines"] = out["sum"] + out["excluded_before_since"]
    out["other_locations"] = [f"{o['file']}:{o['line']}" for o in scan["other"]]
    out["note"] = ONLY_EVENTS_SENTENCE
    return out


def events_by_mode(scan: dict) -> dict:
    return dict(sorted(Counter(e["mode"] for e in scan["events"]).items()))


def render_events(scan: dict) -> list[str]:
    lines = [f"Guard events (bot log, file order): {len(scan['events'])}"]
    for e in scan["events"]:
        lines.append(f"  {e['file']}:{e['line']} {e['timestamp']} "
                     f"action={e['action']} kind={e['kind']} mode={e['mode']}")
    by_mode = events_by_mode(scan)
    if by_mode:
        lines.append("  by announced mode: "
                     + ", ".join(f"mode={m} {n}" for m, n in by_mode.items()))
    return lines


def render_reconciliation(scan: dict, since: str) -> list[str]:
    rec = reconciliation(scan)
    lines = [f"Startup-setting lines (mode announced; not guard events): "
             f"{len(scan['startup'])}"]
    for f in scan["files"]:
        carried = None if f["missing"] else f["mode_before_since"]
        if carried:
            lines.append(f"  {carried['file']}:{carried['line']} {carried['timestamp']} "
                         f"reply_guard={carried['mode']} (dated before --since; "
                         f"not counted; in force when the counted lines begin)")
    for s in scan["startup"]:
        lines.append(f"  {s['file']}:{s['line']} {s['timestamp']} "
                     f"reply_guard={s['mode']} voice_workflows={s['voice_workflows_enabled']}")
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
    lines.append(ONLY_EVENTS_SENTENCE)
    return lines


def gap_summary(path: Path, since: str) -> tuple[int, Counter, list[str]]:
    if not path.exists():
        return 0, Counter(), []
    kinds, texts, total = Counter(), Counter(), 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if str(rec.get("ts", ""))[:10] < since:
            continue
        total += 1
        kinds[(rec.get("source"), rec.get("kind"), rec.get("agent"))] += 1
        texts[" ".join(str(rec.get("text", "")).split())[:120]] += 1
    return total, kinds, [f"{n}x {t}" for t, n in texts.most_common(10)]


def first_audio_p50(log: Path, after: int) -> tuple[int, float | None]:
    if not log.exists():
        return 0, None
    values = []
    seen = 0
    with log.open(errors="replace") as fh:
        for line in fh:
            m = TURN_RE.search(line)
            if not m:
                continue
            seen += 1
            if seen > after:
                values.append(int(m.group(1)))
    return len(values), (statistics.median(values) if values else None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True, help="YYYY-MM-DD (UTC for the database)")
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
                    help="print the same facts as one JSON object and nothing else")
    args = ap.parse_args(argv)

    def print(*values: object) -> None:      # --json prints one object, at the end
        if not args.json:
            builtins.print(*values)

    total, hits = spoken_violations(args.db, args.since)
    rate = (len(hits) / total * 100) if total else 0.0
    print(f"Assistant turns since {args.since}: {total}")
    print(f"  spoken refusal/hand-off: {len(hits)} ({rate:.1f} per 100; "
          f"pre-plan baseline {BASELINE_PER_100:.1f})")
    for row_id, created, kind, sentence in hits[:25]:
        print(f"    #{row_id} {created} {kind}: {sentence[:110]}")

    scan = scan_logs(args.logs, args.since)
    guard, hooks = scan["guard"], scan["hooks"]
    print("Reply guard (bot log):")
    for (action, kind), n in sorted(guard.items()):
        print(f"  {action:<22} {kind:<8} {n}")
    print("Workflow injections (bot log):")
    for (hook, name), n in sorted(hooks.items()):
        print(f"  {hook:<7} {name:<28} {n}")

    n_gaps, kinds, top = gap_summary(args.gaps, args.since)
    print(f"Capability gaps logged: {n_gaps}")
    for (source, kind, agent), n in kinds.most_common():
        print(f"  {source:<12} {kind:<13} {agent or '-':<10} {n}")
    for line in top:
        print(f"    {line}")

    first_audio = None
    if args.turn_lines_after is not None:
        live_log = REPO / "logs" / "bot.launchd.log"
        n, p50 = first_audio_p50(live_log, args.turn_lines_after)
        shown = f"{p50:.0f} ms" if p50 is not None else "n/a"
        print(f"user_end->first_audio: n={n} p50={shown} "
              f"(pre-plan p50 {BASELINE_FIRST_AUDIO_P50_MS} ms; gate {BASELINE_FIRST_AUDIO_P50_MS + 150} ms)")
        first_audio = {"lines_after": args.turn_lines_after, "n": n, "p50_ms": p50}

    if args.events:
        for line in render_events(scan):
            print(line)
    if args.events or args.reconcile:
        for line in render_reconciliation(scan, args.since):
            print(line)

    if args.json:
        # No sentence, gap text or log text: ids, times, counts and the
        # guard's own fields only.
        builtins.print(json.dumps({
            "since": args.since,
            "database": {
                "assistant_turns": total,
                "spoken_violations": len(hits),
                "per_100": round(rate, 1),
                "baseline_per_100": round(BASELINE_PER_100, 1),
                "rows": [{"id": row_id, "created": created, "kind": kind}
                         for row_id, created, kind, _sentence in hits],
            },
            "guard_tallies": [{"action": action, "kind": kind, "count": n}
                              for (action, kind), n in sorted(guard.items())],
            "workflow_injections": [{"hook": hook, "name": name, "count": n}
                                    for (hook, name), n in sorted(hooks.items())],
            "capability_gaps": {
                "count": n_gaps,
                "kinds": [{"source": source, "kind": kind, "agent": agent, "count": n}
                          for (source, kind, agent), n in kinds.most_common()],
            },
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
