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


def test_lost_private_qualifier_is_a_misroute_even_without_canary():
    from tests.evals.local_asr_privacy_stress import grade

    rows = [{"protected": True, "finals": ["Hello, Mortimer."]},
            {"protected": True, "finals": ["My private note says hello, Mortimer."]},
            {"protected": False, "finals": ["Hello, Mortimer."]}]
    assert [row["passed"] for row in grade({"cases": rows})["cases"]] == [False, True, True]
