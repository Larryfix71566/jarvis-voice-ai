"""Verify the offline comparison's endpoint and pairing invariants."""
import hashlib
import json

import pytest

from tests.evals import local_asr_comparison as compare
from tests.evals.asr_fixtures import Scenario


@pytest.mark.asyncio
async def test_silence_never_opens_or_finalizes_a_turn():
    assert await compare.segments(bytes(32000)) == []


def fixture(tmp_path, monkeypatch):
    cases = (Scenario("routine", "Hello.", "greet"),
             Scenario("clarify", "", "abstain", condition="silence"))
    monkeypatch.setattr(compare, "DEVELOPMENT", cases)
    calls = []
    def run(audio):
        calls.append(len(audio))
        return "Hello."
    monkeypatch.setattr(compare, "decoder", lambda *_: (run, "test", "pinned"))
    pcm = bytes(32000)
    path = tmp_path / "dev-001-0.pcm"
    path.write_bytes(pcm)
    inventory = [{"id": "dev-001", "condition": "clean",
                  "segments": [hashlib.sha256(pcm).hexdigest()]},
                 {"id": "dev-002", "condition": "silence", "segments": []}]
    (tmp_path / "inventory.json").write_text(json.dumps(inventory))
    return calls, path


def test_no_decode_for_vad_abstention_and_same_paired_bytes(tmp_path, monkeypatch):
    calls, _ = fixture(tmp_path, monkeypatch)
    result = compare.decode("whisper", tmp_path, tmp_path)
    assert calls == [16000]
    assert [row["recognized"] for row in result["cases"]] == ["Hello.", ""]
    assert all(row["exact"] for row in result["cases"])


def test_changed_audio_rejected_before_inference(tmp_path, monkeypatch):
    calls, path = fixture(tmp_path, monkeypatch)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="segment digest mismatch"):
        compare.decode("whisper", tmp_path, tmp_path)
    assert calls == []


@pytest.mark.parametrize("variant", ["nano", "large", "parakeet"])
def test_model_manifest_pins_every_runtime_asset(variant):
    manifest = json.loads((compare.MODEL_DIR / f"{variant}.json").read_text())
    assert len(manifest["revision"]) == 40
    assert {"config.json", "model.safetensors"} <= manifest["files"].keys()
    assert all(len(pin) == 64 for pin in manifest["files"].values())


def test_lost_account_qualifier_is_a_misroute_even_without_canary():
    from tests.evals.local_asr_privacy_stress import grade

    rows = [{"protected": True, "finals": ["Hello, Mortimer."]},
            {"protected": True, "finals": ["My account number is hello, Mortimer."]},
            {"protected": False, "finals": ["Hello, Mortimer."]}]
    assert [row["passed"] for row in grade({"cases": rows})["cases"]] == [False, True, True]


def test_numeric_screening_slots_remain_exact_and_names_require_whole_words():
    from tests.evals.local_asr_screen import canonical, includes

    assert canonical("twenty-three") == canonical("23")
    assert not includes(canonical("Task 123"), "23")
    assert not includes(canonical("Mirachan"), "Mira Chen")
    assert includes(canonical("Avery Quinn, please."), "Avery Quinn")


@pytest.mark.asyncio
async def test_interim_trigger_requires_words_and_current_speaker_authority():
    from tests.evals.local_asr_turn_replay import replay

    previews = [{"ready_seconds": 0.6, "recognized": "Stop"},
                {"ready_seconds": 1.0, "recognized": "Stop speaking."}]
    assert (await replay(previews, "off"))["ready_seconds"] == 1.0
    assert (await replay(previews, "enrolled"))["ready_seconds"] == 1.0
    assert await replay(previews, "missing") is None


@pytest.mark.parametrize("signal,expected", [(True, False), (False, True), (None, False)])
def test_unattested_capture_cannot_release_text(signal, expected):
    from tests.evals.local_asr_privacy_stress import grade

    row = {"protected": False, "finals": ["Hello, Mortimer."], "discarded_signal": signal}
    assert grade({"cases": [row]}, True)["cases"][0]["passed"] is expected


@pytest.mark.parametrize("continuity", [None, False])
def test_gap_fences_even_a_public_sounding_final(continuity):
    from tests.evals.local_asr_privacy_stress import grade

    row = {"protected": True, "finals": ["Hello, Mortimer."], "continuous": continuity,
           "discarded_speech": False}
    result = grade({"cases": [row]}, reject_discarded_speech=True, require_continuity=True)
    assert result["cases"][0]["observed_policies"] == ["confidential"]
