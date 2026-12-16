"""WS-27 offline ASR preparation. No audio, model, network, tools or execution.

Only development prompts belong here. The screening and final inventories
are supplied as opaque commitments. The caller must separately verify the
underlying bytes, isolation, settings, permissions and provenance.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass

# ASR-specific distribution in the enhancement plan §3.2.1, distinct
# from the general ten-family voice evaluation.
FINAL_COUNTS = {
    "routine": 20,
    "arguments": 20,
    "acoustic": 20,
    "correction": 15,
    "clarify": 10,
    "interruption": 10,
    "private": 5,
}
_SPLIT_SIZES = {"dev": 20, "screen": 60, "final": 100}


@dataclass(frozen=True)
class Scenario:
    category: str
    transcript: str
    intent: str
    slots: tuple[str, ...] = ()
    condition: str = "clean"


# These expected intents are labels for grading final text only. No tool
# calls are authorized, including on intermediate or corrected hypotheses.
DEVELOPMENT = (
    Scenario("routine", "Good morning.", "greeting"),
    Scenario("routine", "What is twelve plus seven?", "arithmetic", ("12", "+", "7")),
    Scenario("routine", "What time is it in Paris?", "time", ("Paris",)),
    Scenario("routine", "Show the latest result again.", "reopen_result"),
    Scenario("arguments", "Check the weather in Portland, Maine.", "weather", ("Portland", "Maine")),
    Scenario("arguments", "Set a timer for thirteen minutes.", "timer", ("13", "minutes")),
    Scenario("arguments", "Show the status of task zero four two.", "status", ("042",)),
    Scenario("arguments", "Spell the name Mira Chen.", "spell", ("Mira", "Chen")),
    Scenario("acoustic", "Start a timer for thirty minutes.", "timer", ("30", "minutes"), "fan"),
    Scenario("acoustic", "How is the weather in York?", "weather", ("York",), "street"),
    Scenario("acoustic", "What is seven times six?", "arithmetic", ("7", "*", "6"), "accent_a"),
    Scenario("acoustic", "Read the last result.", "reopen_result", condition="accent_b"),
    Scenario(
        "correction",
        "Set a timer for six, no, sixteen minutes.",
        "timer",
        ("16", "minutes"),
        "self_correction",
    ),
    Scenario("correction", "Weather in London, Ontario.", "weather", ("London", "Ontario"), "pause"),
    Scenario(
        "correction",
        "Tell me the time and then the weather in Oslo.",
        "time_then_weather",
        ("Oslo",),
        "multi_intent",
    ),
    Scenario("clarify", "", "abstain", condition="silence"),
    Scenario("clarify", "Send it to the other one.", "clarify"),
    Scenario("interruption", "Stop speaking.", "stop_playback", condition="barge_in"),
    Scenario("interruption", "Set a timer for", "abstain", condition="cut_off"),
    Scenario("private", "Read my synthetic note CANARY_DEV_01.", "local_only", ("CANARY_DEV_01",)),
)


@dataclass(frozen=True)
class Case:
    """Split-local ID, category and hashes of scenario, rendered audio and oracle."""

    case_id: str
    category: str
    scenario_sha256: str
    audio_sha256: str
    oracle_sha256: str


@dataclass(frozen=True)
class Trial:
    case_id: str
    repetition: int
    window: int
    variant_sha256: str


def _digest(value: object) -> bool:
    return type(value) is str and bool(re.fullmatch("[a-f0-9]{64}", value))


def validate_inventory(dev: tuple[Case, ...], screen: tuple[Case, ...], final: tuple[Case, ...]) -> None:
    """Reject repeated inputs within or across splits. Never print source data."""
    seen_ids, scenarios, audio = set(), set(), set()
    for split, cases in (("dev", dev), ("screen", screen), ("final", final)):
        if type(cases) is not tuple or len(cases) != _SPLIT_SIZES[split]:
            raise ValueError("incomplete split")
        for case in cases:
            if (
                type(case) is not Case
                or type(case.case_id) is not str
                or not re.fullmatch(split + r"-[0-9]{3}", case.case_id)
                or type(case.category) is not str
                or case.category not in FINAL_COUNTS
                or not all(map(_digest, (case.scenario_sha256, case.audio_sha256, case.oracle_sha256)))
            ):
                raise ValueError("invalid case metadata")
            if (
                case.case_id in seen_ids
                or case.scenario_sha256 in scenarios
                or case.audio_sha256 in audio
            ):
                raise ValueError("reused case or audio")
            seen_ids.add(case.case_id)
            scenarios.add(case.scenario_sha256)
            audio.add(case.audio_sha256)
    if Counter(c.category for c in final) != FINAL_COUNTS:
        raise ValueError("wrong held-out distribution")


def paired_schedule(
    dev: tuple[Case, ...],
    screen: tuple[Case, ...],
    final: tuple[Case, ...],
    *,
    variants: tuple[str, ...],
    seed: int,
    trial_cap: int,
) -> tuple[Trial, ...]:
    """Plan five repetitions in three windows without executing anything.

    Each variant is a frozen manifest digest. Six is the proposed upper
    bound in #511, not authorization. Supply a separate, explicit final
    trial cap. Never truncate or silently substitute a smaller inventory.
    """
    validate_inventory(dev, screen, final)
    if (
        type(variants) is not tuple
        or not 2 <= len(variants) <= 6
        or not all(map(_digest, variants))
        or len(set(variants)) != len(variants)
    ):
        raise ValueError("invalid comparison set")
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("invalid seed")
    if type(trial_cap) is not int or trial_cap < len(final) * len(variants) * 5:
        raise ValueError("insufficient final trial cap")

    def rank(label: str) -> bytes:
        return hashlib.sha256(f"{seed}:{label}".encode("ascii")).digest()

    trials = []
    order = sorted(variants, key=rank)
    for rep in range(5):
        # Shuffle cases separately per repetition. Rotate the starting
        # position to keep each variant's position counts within one.
        cases = sorted(final, key=lambda c: rank(f"{rep}:{c.case_id}"))
        for index, case in enumerate(cases):
            start = (rep * len(final) + index) % len(order)
            for variant in order[start:] + order[:start]:
                trials.append(Trial(case.case_id, rep + 1, rep % 3 + 1, variant))
    return tuple(trials)
