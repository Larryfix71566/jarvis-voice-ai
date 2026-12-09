#!/usr/bin/env python3
"""Generate and manage launchd agents for Mortimer's persistent processes
(gap-closure plan GC7). One XML template, values substituted through
xml.sax.saxutils.escape -- a raw `&&` inside a plist <string> is invalid
XML and `launchctl bootstrap` rejects the file outright, so every
substituted value (repo path, every argv element) is escaped."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import xml.sax.saxutils as saxutils
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# `python scripts/launchd_gen.py` puts scripts/ on sys.path, not the repo.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis.status.services import launchd_state  # noqa: E402  (after the path fix)
TEMPLATE_PATH = ROOT / "scripts" / "launchd" / "com.mortimer.template.plist"

# service -> shell command run inside `bash -c "cd <repo> && <cmd>"`
SERVICES = {
    "vault": "exec ./scripts/run_kb.sh",
    "bot": "./scripts/wait_for.sh 127.0.0.1 8484 30 vault && exec ./scripts/run_bot.sh",
    "extractor": "exec ./scripts/run_memory_extractor.sh",
    "admin": "exec ./scripts/run_admin.sh",
    "costs": "exec ./scripts/run_costs.sh",
}
# Calendar jobs: job -> (argv, hour, minute); direct argv, StartCalendarInterval,
# no KeepAlive. `{repo}` in an argv element is filled by render().
#
# backup — 2026-09-05: the SYSTEM python, deliberately, not the project venv.
# .venv/bin/python is a symlink into uv's managed interpreter store
# (~/.local/share/uv/python/cpython-*/), which uv can move or collect on any
# python upgrade. This job has no fallback (unlike run_bot.sh, which does
# `if [ -x .venv/bin/python ] … else python3`), so a moved interpreter means
# the 03:15 backup stops silently and forever, and you find out the night you
# need a restore. backup_db.py is stdlib-only by design —
# test_backup_db_uses_only_stdlib enforces it, so this stays safe.
#
# status-daily — status spec T4.5: the daily catalog/subscription/key check.
# It needs the project's dependencies, so it runs the venv, and it sources
# .env the way scripts/run_admin.sh does so it sees the same
# OPENAI_BASE_URL/OPENAI_MODEL as the sidecar.
#
# sandbox-prune — 2026-10-17: deletes finished sandbox VM clones (see
# sandbox/prune.py for the rules). The in-process hooks handle the common
# paths; this catches what a host restart or an abandoned session leaves
# behind. Stdlib-only, so the system python is correct here as for backup.
CALENDAR_JOBS = {
    "backup": (["/usr/bin/python3", "scripts/backup_db.py"], 3, 15),
    "sandbox-prune": (["/usr/bin/python3", "-m", "sandbox.prune"], 4, 20),
    "status-daily": (["/bin/bash", "-c", "cd {repo} && set -a && . ./.env && set +a && exec .venv/bin/python -m jarvis.status.daily"], 6, 30),
}
ALL_SERVICES = (*SERVICES, *CALENDAR_JOBS)

# WS-44: local speech (127.0.0.1:7863) is a daemon like SERVICES. It joins the
# default set whenever JARVIS_TTS_PROVIDER is a value the provider factory
# accepts (kokoro or designed; unset means kokoro), or when --speech is
# passed. Speech is local only, so that is every valid configuration. Kept
# out of SERVICES on purpose (mortimer.sh's drift guard compares that roster).
OPTIONAL_SERVICES = {
    "speech": "exec ./services/mortimer-speech/run.sh",
}
KNOWN_SERVICES = (*ALL_SERVICES, *OPTIONAL_SERVICES)


def speech_wanted(flag: bool = False, environ: dict | None = None) -> bool:
    from jarvis.bot.providers import TTS_LOCAL_PROVIDERS, TTSConfigError, tts_provider

    if flag:
        return True
    try:
        return tts_provider(environ) in TTS_LOCAL_PROVIDERS
    except TTSConfigError:
        return False


def _esc(s: object) -> str:
    return saxutils.escape(str(s))


def _args_xml(args: list[str]) -> str:
    return "".join(f"<string>{_esc(a)}</string>" for a in args)


def render(svc: str, repo: Path, hour: int | None = None, minute: int | None = None) -> str:
    """Render one service's plist. `repo` is a parameter (not the module's
    ROOT) so tests can render against a fake path, including one containing
    a bare `&` -- the escaping must survive that. `hour`/`minute` override
    the schedule of `backup` only (the --hour/--minute CLI flags); every
    other calendar job keeps its CALENDAR_JOBS time."""
    template = TEMPLATE_PATH.read_text()
    repo_str = str(repo)
    if svc in CALENDAR_JOBS:
        argv, job_hour, job_minute = CALENDAR_JOBS[svc]
        if svc == "backup":
            job_hour = job_hour if hour is None else hour
            job_minute = job_minute if minute is None else minute
        args_xml = _args_xml([a.replace("{repo}", repo_str) for a in argv])
        schedule = (
            "<key>StartCalendarInterval</key><dict>"
            f"<key>Hour</key><integer>{int(job_hour)}</integer>"
            f"<key>Minute</key><integer>{int(job_minute)}</integer>"
            "</dict>"
        )
    elif svc in SERVICES or svc in OPTIONAL_SERVICES:
        cmd = SERVICES.get(svc) or OPTIONAL_SERVICES[svc]
        args_xml = _args_xml(["/bin/bash", "-c", f"cd {repo_str} && {cmd}"])
        schedule = "<key>KeepAlive</key><true/><key>RunAtLoad</key><true/>"
    else:
        raise ValueError(f"unknown service: {svc}")
    out = template
    out = out.replace("__SVC__", _esc(svc))
    out = out.replace("__ARGS__", args_xml)
    out = out.replace("__REPO__", _esc(repo_str))
    out = out.replace("__SCHEDULE__", schedule)
    return out


def _uid() -> int:
    return os.getuid()


def plist_path(svc: str, home: Path | None = None) -> Path:
    base = home if home is not None else Path.home()
    return base / "Library" / "LaunchAgents" / f"com.mortimer.{svc}.plist"


def _selected(only: str | None, speech: bool = False) -> tuple[str, ...]:
    if only is None:
        return (*ALL_SERVICES, "speech") if speech_wanted(speech) else ALL_SERVICES
    if only not in KNOWN_SERVICES:
        raise ValueError(f"unknown service: {only}")
    return (only,)


def write_all(repo: Path, hour: int, minute: int, home: Path | None = None,
              only: str | None = None, speech: bool = False) -> list[Path]:
    plist_path(ALL_SERVICES[0], home).parent.mkdir(parents=True, exist_ok=True)
    written = []
    for svc in _selected(only, speech):
        p = plist_path(svc, home)
        p.write_text(render(svc, repo, hour, minute))
        written.append(p)
    return written


def install(repo: Path, hour: int, minute: int, only: str | None = None,
            speech: bool = False) -> None:
    """`only` installs one job without booting the others out and back in --
    adding a calendar job must not restart the running bot."""
    write_all(repo, hour, minute, only=only, speech=speech)
    for svc in _selected(only, speech):
        target = f"gui/{_uid()}/com.mortimer.{svc}"
        # bootout first: bootstrap fails if the label is already loaded, and
        # a failed bootout (not currently loaded) is expected, not an error.
        subprocess.run(["launchctl", "bootout", target], check=False, capture_output=True)
        subprocess.run(["launchctl", "bootstrap", f"gui/{_uid()}", str(plist_path(svc))], check=False)


def uninstall() -> None:
    for svc in KNOWN_SERVICES:  # bootout of a never-loaded label is harmless
        target = f"gui/{_uid()}/com.mortimer.{svc}"
        subprocess.run(["launchctl", "bootout", target], check=False)


def status() -> dict[str, str]:
    # The per-service `launchctl print` parse lives in
    # jarvis/status/services.py:launchd_state (status spec T2.3, R8), so
    # this CLI and the status tools can never disagree.
    return {svc: launchd_state(svc) for svc in ALL_SERVICES}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage Mortimer's launchd agents (GC7).")
    parser.add_argument("--write", action="store_true", help="write plists only (default action)")
    parser.add_argument("--install", action="store_true", help="write, then bootstrap each service")
    parser.add_argument("--uninstall", action="store_true", help="bootout each service")
    parser.add_argument("--status", action="store_true", help="print loaded/not-loaded per service")
    parser.add_argument("--dry-run", action="store_true", help="print rendered plists, write nothing")
    parser.add_argument("--hour", type=int, default=3, help="backup schedule hour (default 3)")
    parser.add_argument("--minute", type=int, default=15, help="backup schedule minute (default 15)")
    parser.add_argument("--speech", action="store_true",
                        help="include the optional local speech service (com.mortimer.speech); "
                             "implied when JARVIS_TTS_PROVIDER=kokoro")
    parser.add_argument("--only", choices=KNOWN_SERVICES, default=None,
                        help="write/install just this service, leaving the others untouched")
    args = parser.parse_args(argv)

    if args.dry_run:
        for svc in _selected(None, args.speech):
            print(render(svc, ROOT, args.hour, args.minute))
        return 0
    if args.uninstall:
        uninstall()
        return 0
    if args.status:
        for svc, state in status().items():
            print(f"{svc}: {state}")
        return 0
    if args.install:
        install(ROOT, args.hour, args.minute, only=args.only, speech=args.speech)
        return 0
    for p in write_all(ROOT, args.hour, args.minute, only=args.only, speech=args.speech):
        print(f"wrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
