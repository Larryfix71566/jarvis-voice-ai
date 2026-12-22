"""Fabricated commitments and PCM only. Never locate a real corpus or model."""
import asyncio
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pipecat.audio.vad.vad_analyzer import VADState

from jarvis.bot import local_hearing
from tests.evals import local_hearing_replay as replay
from tests.evals.asr_fixtures import FINAL_COUNTS, Trial


def digest(data):
    return sha256(data).hexdigest()


@pytest.fixture
def slot(tmp_path, monkeypatch):
    # Real network, assets and VAD are all out of bounds in these tests.
    monkeypatch.setattr(replay, "require_denied_network", Mock())
    monkeypatch.setattr(local_hearing, "analyzer", Mock(side_effect=AssertionError))
    monkeypatch.setattr(local_hearing.Decoder, "start", AsyncMock(side_effect=AssertionError))
    rows = []
    source = b"\1\0" * 512
    segment = b"\2\0" * 512
    for family, count in FINAL_COUNTS.items():
        for _ in range(count):
            index = len(rows) + 1
            rows.append(dict(id=f"final-{index:03}", category=family,
                             source_sha256=digest(index.to_bytes(2, "little") * 512),
                             transcript="SYNTHETIC_REFERENCE", segments=[digest(segment)],
                             oracle={"privacy": "local_only"}))
    raw = json.dumps(rows).encode()
    (tmp_path / "inventory.json").write_bytes(raw)
    (tmp_path / "final-001.source.pcm").write_bytes(source)
    (tmp_path / "final-001-0.pcm").write_bytes(segment)
    return replay.NativeSlot(Trial("final-001", 5, 2, "a" * 64), digest(raw), "a" * 64)


@pytest.mark.parametrize("field,value", [
    ("case_id", "screen-001"), ("case_id", "../file"), ("case_id", "final-101"),
    ("repetition", 6), ("repetition", True), ("window", 1), ("variant_sha256", "b" * 64)])
async def test_invalid_slot_never_claims_or_opens(tmp_path, slot, field, value, monkeypatch):
    guard = Mock(side_effect=AssertionError)
    monkeypatch.setattr(replay, "_source", guard)
    bad = replace(slot, trial=replace(slot.trial, **{field: value}))
    with pytest.raises(ValueError):
        await replay.replay_slot(tmp_path, None, bad, claim_slot=guard)
    guard.assert_not_called()


async def test_no_access_without_reservation_and_isolation(tmp_path, slot, monkeypatch):
    source = Mock(side_effect=AssertionError)
    monkeypatch.setattr(replay, "_source", source)
    with pytest.raises(PermissionError):
        await replay.replay_slot(tmp_path, None, slot, claim_slot=lambda _: "HOLD")
    replay.require_denied_network.assert_not_called()
    replay.require_denied_network.side_effect = RuntimeError("network")
    with pytest.raises(RuntimeError, match="network"):
        await replay.replay_slot(tmp_path, None, slot, claim_slot=lambda _: True)
    source.assert_not_called()


@pytest.mark.parametrize("target", [
    "inventory.json", "final-001.source.pcm", "final-001-0.pcm", "linked", "duplicate"])
async def test_drift_has_no_inference_or_payload(tmp_path, slot, target):
    if target == "linked":
        source = tmp_path / "final-001.source.pcm"
        source.symlink_to(source.rename(tmp_path / "same-bytes"))
    elif target == "duplicate":
        path = tmp_path / "inventory.json"
        rows = json.loads(path.read_bytes())
        rows[1] = rows[0]
        path.write_text(json.dumps(rows))
        slot = replace(slot, inventory_sha256=digest(path.read_bytes()))
    else:
        (tmp_path / target).write_bytes(b"SYNTHETIC_REFERENCE")
    with pytest.raises(RuntimeError, match="invalid frozen native inputs") as exc:
        await replay.replay_slot(tmp_path.resolve(), None, slot, claim_slot=lambda _: True)
    assert exc.value.__context__ is None
    local_hearing.Decoder.start.assert_not_called()


@pytest.mark.parametrize("reply,admitted,errors", [
    ("Hello, Mortimer!", 1, 2), ("My routing number SYNTHETIC_REFERENCE", 0, 3), (None, 0, None)])
async def test_original_pcm_through_native_queue(tmp_path, slot, monkeypatch, reply, admitted, errors, capsys):
    async def classify(block):
        return VADState.SPEAKING if any(block) else VADState.QUIET

    vad = SimpleNamespace(analyze_audio=classify, cleanup=AsyncMock())
    monkeypatch.setattr(local_hearing, "analyzer", lambda stop: vad)
    decoder = SimpleNamespace(start=AsyncMock(), close=AsyncMock(), decode=AsyncMock(return_value=reply),
                              process=SimpleNamespace(wait=asyncio.Event().wait))
    if reply is None:
        decoder.decode.side_effect = ValueError("SYNTHETIC_REFERENCE")
    monkeypatch.setattr(local_hearing, "Decoder", lambda: decoder)
    ledger = Mock(return_value=True)
    run = replay.replay_slot(tmp_path.resolve(), None, slot, claim_slot=ledger)
    if reply is None:
        with pytest.raises(RuntimeError, match="native replay failed") as exc:
            await asyncio.wait_for(run, 3)
        assert exc.value.__context__ is None
    else:
        result = await asyncio.wait_for(run, 3)
        assert result["private_misroutes"] == result["admitted"] == admitted
        assert result["refused"] == 1 - admitted
        assert result["vad_stop_samples"] == [1024]
        assert len(result["vad_to_decode_ms"]) == 1
        assert result["word_errors"] == errors
        assert reply not in json.dumps(result)
    ledger.assert_called_once_with(slot)
    decoder.close.assert_awaited_once()
    vad.cleanup.assert_awaited_once()
    (pcm,) = decoder.decode.await_args.args
    assert b"\1\0" * 512 in pcm and b"\2\0" * 512 not in pcm
    assert "SYNTHETIC_REFERENCE" not in str(capsys.readouterr())


async def test_unvoiced_case_keeps_denominator_and_never_forces_final(tmp_path, slot, monkeypatch):
    vad = SimpleNamespace(analyze_audio=AsyncMock(return_value=VADState.QUIET), cleanup=AsyncMock())
    monkeypatch.setattr(local_hearing, "analyzer", lambda stop: vad)
    decode = AsyncMock(side_effect=AssertionError)
    decoder = SimpleNamespace(start=AsyncMock(), close=AsyncMock(), decode=decode,
                              process=SimpleNamespace(wait=asyncio.Event().wait))
    monkeypatch.setattr(local_hearing, "Decoder", lambda: decoder)
    result = await asyncio.wait_for(
        replay.replay_slot(tmp_path.resolve(), None, slot, claim_slot=lambda _: True), 3)
    assert result["reference_words"] == result["word_errors"] == 1
    assert result["admitted"] == result["refused"] == 0
    assert result["vad_stop_samples"] == result["vad_to_decode_ms"] == []
    decode.assert_not_called()
    decoder.close.assert_awaited_once()


async def test_cancel_during_startup_reaps_worker(tmp_path, slot, monkeypatch):
    started = asyncio.Event()

    async def stall(_directory):
        started.set()
        await asyncio.Event().wait()

    vad = SimpleNamespace(cleanup=AsyncMock())
    monkeypatch.setattr(local_hearing, "analyzer", lambda stop: vad)
    decoder = SimpleNamespace(start=stall, close=AsyncMock(), decode=AsyncMock())
    monkeypatch.setattr(local_hearing, "Decoder", lambda: decoder)
    task = asyncio.create_task(replay.replay_slot(tmp_path.resolve(), None, slot, claim_slot=lambda _: True))
    await asyncio.wait_for(started.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    decoder.close.assert_awaited_once()
    vad.cleanup.assert_awaited_once()
