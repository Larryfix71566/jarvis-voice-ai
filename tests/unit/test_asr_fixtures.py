"""Use fabricated hashes only. No real screening or held-out material."""

from collections import Counter
from dataclasses import replace
from hashlib import sha256

import pytest

from tests.evals.asr_fixtures import (
    DEVELOPMENT,
    Case,
    paired_schedule,
    validate_inventory,
)


def digest(label):
    return sha256(label.encode()).hexdigest()


def inventory(split, categories):
    def make(i, category):
        key = f"{split}-{i:03}"
        return Case(
            key, category, digest("scenario" + key), digest("audio" + key), digest("oracle" + key)
        )

    return tuple(make(i, cat) for i, cat in enumerate(categories, start=1))


DEV = inventory("dev", (x.category for x in DEVELOPMENT))
SCREEN = inventory("screen", ["routine"] * 60)
FINAL = inventory(
    "final",
    ["routine"] * 20
    + ["arguments"] * 20
    + ["acoustic"] * 20
    + ["correction"] * 15
    + ["clarify"] * 10
    + ["interruption"] * 10
    + ["private"] * 5,
)
PINS = tuple(digest(f"variant-{i}") for i in range(6))


def schedule(**kwargs):
    args = {
        "dev": DEV,
        "screen": SCREEN,
        "final": FINAL,
        "variants": PINS,
        "seed": 717,
        "trial_cap": 3000,
    }
    return paired_schedule(**{**args, **kwargs})


def test_development_has_unique_inputs_and_exact_critical_oracles():
    assert len({c.transcript for c in DEVELOPMENT}) == len(DEVELOPMENT) == 20
    assert {c.category for c in DEVELOPMENT} == {c.category for c in FINAL}
    assert next(c for c in DEVELOPMENT if c.condition == "silence").intent == "abstain"
    assert next(c for c in DEVELOPMENT if c.condition == "cut_off").intent == "abstain"
    assert next(c for c in DEVELOPMENT if c.condition == "self_correction").slots == ("16", "minutes")
    assert next(c for c in DEVELOPMENT if c.intent == "status").slots == ("042",)
    assert all(c.intent == "local_only" for c in DEVELOPMENT if c.category == "private")


@pytest.mark.parametrize("n", range(2, 7))
def test_complete_balanced_paired_schedule(n):
    pins = PINS[:n]
    trials = schedule(variants=pins, trial_cap=n * 500)
    assert len(set(trials)) == len(trials) == n * 500
    assert {t.window for t in trials} == {1, 2, 3}
    assert Counter(t.case_id for t in trials) == {c.case_id: n * 5 for c in FINAL}
    assert Counter((t.repetition, t.case_id) for t in trials) == {
        (rep, c.case_id): n for rep in range(1, 6) for c in FINAL
    }
    for index in range(0, len(trials), n):
        block = trials[index : index + n]
        assert len({(t.case_id, t.repetition, t.window) for t in block}) == 1
        assert {t.variant_sha256 for t in block} == set(pins)
    for index in range(n):
        counts = Counter(t.variant_sha256 for t in trials[index::n])
        assert len(counts) == n and max(counts.values()) - min(counts.values()) <= 1


def test_replay_order_does_not_depend_on_input_order():
    trials = schedule()
    assert schedule(final=FINAL[::-1], variants=PINS[::-1]) == trials
    assert schedule(seed=718) != trials


@pytest.mark.parametrize(
    "change",
    [
        {"trial_cap": 2999},
        {"trial_cap": True},
        {"seed": -1},
        {"seed": True},
        {"variants": PINS[:1]},
        {"variants": PINS + (digest("seventh"),)},
        {"variants": PINS[:2] * 2},
        {"variants": (PINS[0], "unknown")},
        {"dev": DEV[:-1]},
        {"screen": SCREEN[:-1]},
        {"final": FINAL[:-1]},
    ],
)
def test_no_unpaired_or_silently_reduced_comparisons(change):
    with pytest.raises(ValueError):
        schedule(**change)


@pytest.mark.parametrize(
    "change",
    [
        {"category": "private"},
        {"category": "unknown"},
        {"case_id": "screen-001"},
        {"case_id": FINAL[1].case_id},
        {"audio_sha256": DEV[0].audio_sha256},
        {"scenario_sha256": SCREEN[1].scenario_sha256},
        {"oracle_sha256": "TBD"},
        {"audio_sha256": None},
        {"scenario_sha256": "CANARY_DO_NOT_PRINT"},
    ],
)
def test_split_and_pin_failures_are_sanitized(change):
    altered = (replace(FINAL[0], **change),) + FINAL[1:]
    with pytest.raises(ValueError) as exc:
        validate_inventory(DEV, SCREEN, altered)
    assert "CANARY" not in str(exc.value)
