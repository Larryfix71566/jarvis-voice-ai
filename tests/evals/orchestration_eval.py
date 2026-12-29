"""Routing accuracy and speed of the WS-42 orchestrator on its own.

    RUN_LIVE=1 python -m tests.evals.orchestration_eval [--runs 3] [--prestart] [--only TEXT]

routing_eval.py drives the voice model with delegate_task and does not cover
hand_off. This sends the cases in cases.yaml that belong to a specialist
straight to the routing step (decide_route, with the production prompt, model
and checks) and compares the specialists it picks.

Each case is one real call on the Claude subscription. Nothing else happens: no
specialist runs, no tool is called and usage rows go to a temporary database.
The cases for direct tools, clarifying questions and plain answers are left
out, because the voice model settles those before it hands off.

--prestart keeps a CLI waiting between cases, as a session does. Run it with
and without to compare the times. Exits 0 when at least 90% are right.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from tests.evals.routing_eval import (  # noqa: E402
    ACCURACY_THRESHOLD,
    CASES_PATH,
    _category_of,
    _normalize,
    format_category_report,
    summarize_categories,
)

# A session's next request comes after someone has spoken, so a waiting CLI has
# had time to finish starting. Without this gap --prestart measures the start.
PRESTART_GAP_S = 2.0


def roster() -> list[dict]:
    data = yaml.safe_load((REPO_ROOT / "config" / "agents.yaml").read_text(encoding="utf-8"))
    return data["sub_agents"]


def specialist_cases(cases: list[dict]) -> list[dict]:
    """The cases the voice model hands off: those that expect a specialist."""
    return [case for case in cases if _normalize(case["expect"]) != {"none"}]


def production_prompt(agents: list[dict]) -> str:
    from jarvis.model_catalog import render_model_catalog
    from jarvis.prompts import build_orchestrator_prompt, render_agent_catalog

    return build_orchestrator_prompt(
        jarvis_name=os.environ.get("JARVIS_NAME", "Mortimer"),
        timezone=os.environ.get("JARVIS_TIMEZONE", "America/New_York"),
        agent_catalog=render_agent_catalog(agents), model_catalog=render_model_catalog())


def format_times(times_ms: list[float]) -> str:
    if not times_ms:
        return "decision time: no decision succeeded"
    ordered = sorted(times_ms)
    p90 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))]
    return (f"decision time: median {statistics.median(ordered):.0f} ms, "
            f"p90 {p90:.0f} ms, {len(ordered)} decisions")


async def score(cases: list[dict], decide, *, before=None) -> tuple[list[tuple[str, bool]], list[float]]:
    """([(category, right)], [ms of each decision]). A failed call is a miss
    and has no time."""
    results: list[tuple[str, bool]] = []
    times: list[float] = []
    for index, case in enumerate(cases, 1):
        expected = _normalize(case["expect"])
        if before is not None:
            await before()
        started = time.monotonic()
        try:
            decision = await decide(case["input"])
        except Exception as exc:  # noqa: BLE001 — one failed call must not end the run
            picked, said = set(), f"{type(exc).__name__}: {exc} {getattr(exc, 'detail', '')}".strip()
        else:
            times.append((time.monotonic() - started) * 1000)
            picked = {step.agent_name for step in decision.steps}
            said = (f"asked: {decision.ask_user}" if decision.ask_user
                    else " | ".join(f"{step.agent_name}: {step.task}" for step in decision.steps))
        right = picked == expected
        results.append((_category_of(expected), right))
        print(f"[{index:2d}/{len(cases)}] {'ok  ' if right else 'MISS'} "
              f"expect={sorted(expected)} got={sorted(picked)}  {case['input']!r}")
        if not right:
            print(f"{'':>9}{said}")
    return results, times


async def run(args: argparse.Namespace) -> int:
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")  # The CLI path; exported variables win.
    folder = tempfile.TemporaryDirectory(prefix="orchestration-eval-")
    os.environ["JARVIS_DB_PATH"] = str(Path(folder.name) / "eval.db")
    for name in ("JARVIS_MODEL_ROUTING_ENABLED", "JARVIS_SUBSCRIPTION_TEXT_ENABLED",
                 "JARVIS_ORCHESTRATOR_ENABLED"):
        os.environ[name] = "1"

    from jarvis.agents.orchestration import DecisionPrestart, decide_route
    from jarvis.db import run_migrations
    from jarvis.privacy_policy import DataPolicy

    run_migrations()
    agents = roster()
    prompt = production_prompt(agents)
    cases = specialist_cases(yaml.safe_load(CASES_PATH.read_text(encoding="utf-8")))
    cases = [case for case in cases if args.only.lower() in case["input"].lower()] * args.runs
    if not cases:
        print(f"no case contains {args.only!r}")
        return 2
    prestart = DecisionPrestart() if args.prestart else None

    async def decide(words: str):
        return await decide_route(
            system_prompt=prompt, transcript=words, note="", tail="",
            data_policy=DataPolicy("approved_external", "orchestration-eval"),
            agent_names=[agent["name"] for agent in agents],
            client_factory=prestart.client if prestart else None)

    async def wait_for_cli() -> None:
        prestart.ready()
        await asyncio.sleep(PRESTART_GAP_S)

    print(f"{len(cases)} calls on the Claude subscription; pre-start {'on' if prestart else 'off'}")
    try:
        if prestart:
            prestart.start()
        results, times = await score(cases, decide, before=wait_for_cli if prestart else None)
    finally:
        if prestart:
            await prestart.aclose()
        folder.cleanup()
    right = sum(ok for _, ok in results)
    accuracy = right / len(results)
    print(f"\nOrchestrator routing: {right}/{len(results)} = {accuracy:.0%} "
          f"(threshold {ACCURACY_THRESHOLD:.0%})")
    print(format_category_report(summarize_categories(results), floors={}))
    print(format_times(times))
    return 0 if accuracy >= ACCURACY_THRESHOLD else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the orchestrator's specialist picks.")
    parser.add_argument("--runs", type=int, default=1, choices=range(1, 6))
    parser.add_argument("--prestart", action="store_true")
    parser.add_argument("--only", default="", help="only cases whose words contain this")
    args = parser.parse_args(argv)
    if os.environ.get("RUN_LIVE") != "1":
        print("orchestration_eval makes real calls on the Claude subscription; re-run with RUN_LIVE=1")
        return 2
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
