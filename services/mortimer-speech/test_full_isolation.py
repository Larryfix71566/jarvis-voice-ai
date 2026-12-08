"""Full Isolation service contract. No model weights, native binary or media."""
from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from contextlib import contextmanager

import numpy as np
import pytest
from aiohttp import ClientPayloadError
from aiohttp.test_utils import TestClient, TestServer

import mortimer_speech as ms

VOICE = "designed:synthetic"


def voice_dir(tmp_path, **overrides):
    home = tmp_path / "synthetic"
    home.mkdir()
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text("{}")
    (home / "reference.wav").write_bytes(b"synthetic test fixture")
    payload = {
        "voice": VOICE,
        "model": str(model),
        "reference_sha256": hashlib.sha256(b"synthetic test fixture").hexdigest(),
        "ref_audio": "reference.wav",
        "ref_text": "Synthetic.",
        "output_effect": ms.FULL_ISOLATION,
    }
    (home / ms.VOICE_FILE).write_text(json.dumps(payload | overrides))
    return home


def test_manifest_requires_an_explicit_local_effect(tmp_path):
    home = voice_dir(tmp_path)
    assert ms._load_voice_dir(home).output_effect == ms.FULL_ISOLATION
    manifest = home / ms.VOICE_FILE
    payload = json.loads(manifest.read_text())
    manifest.write_text(json.dumps(payload | {"model": "hub/remote"}))
    with pytest.raises(ValueError, match="local model"):
        ms._load_voice_dir(home)
    manifest.write_text(json.dumps(payload | {"output_effect": "other"}))
    with pytest.raises(ValueError, match="unknown"):
        ms._load_voice_dir(home)


def test_manifest_rejects_an_escaping_reference(tmp_path):
    home = voice_dir(tmp_path)
    outside = tmp_path / "outside.wav"
    sample = home / "reference.wav"
    sample.rename(outside)
    sample.symlink_to(outside)
    with pytest.raises(ValueError, match="escapes"):
        ms._load_voice_dir(home)


class FakeModel:
    def __init__(self):
        self.n = 2
        self.chunks = None
        self.closed = threading.Event()
        self.pulls = 0
        self.gate = None
        self.entered = threading.Event()

    def generate(self, **_):
        try:
            chunks = (self.chunks if self.chunks is not None else
                      (np.ones(3) for _ in range(self.n)))
            for audio in chunks:
                self.entered.set()
                if self.gate is not None:
                    self.gate.wait(timeout=2)
                self.pulls += 1
                yield type("Result", (), {"sample_rate": 24000, "audio": audio})()
        finally:
            self.closed.set()


class FakeEffects:
    def __init__(self):
        self.close = threading.Event()
        self.flushes = 0
        self.failure = None
        self.feeds = 0
        self.buffer_until_flush = False

    @contextmanager
    def stream(self, stop):
        self.stop = stop
        try:
            yield self
        finally:
            self.close.set()

    def feed(self, audio):
        if not len(audio):
            return
        self.feeds += 1
        if self.failure == self.feeds:
            raise ValueError("PRIVATE_DO_NOT_REPORT")
        if not self.buffer_until_flush:
            yield b"\x03\x00"

    def finish(self):
        self.flushes += 1
        yield b"\x04\x00"


class Daniel:
    name = "fake-kokoro"

    def voices(self):
        return ["bm_daniel"]

    async def stream(self, *_):
        yield b"\x05\x00"


async def wait_for(predicate):
    async def poll():
        while not predicate():
            await asyncio.sleep(0.002)

    await asyncio.wait_for(poll(), timeout=3)


@pytest.fixture
async def system(tmp_path):
    model = FakeModel()
    effect = FakeEffects()
    eng = ms.DesignedVoiceEngine(
        {VOICE: ms._load_voice_dir(voice_dir(tmp_path))},
        load_model=lambda _: model,
        load_reference=lambda _: object(),
        load_isolation=lambda _: effect,
    )
    app = ms.make_app(ms.CombinedEngine(Daniel(), eng))
    eng.warm(VOICE)
    await wait_for(lambda: eng.states()[VOICE] == "ready")
    try:
        async with TestClient(TestServer(app, handler_cancellation=True)) as client:
            yield client, eng, model, effect
    finally:
        if model.gate is not None:
            model.gate.set()
        eng.shutdown()


async def test_selected_effect_streams_and_flushes_once_per_normal_turn(system):
    client, _, model, effect = system
    for _ in range(2):
        async with client.post("/synthesize", json={"voice": VOICE, "text": "Synthetic."}) as resp:
            assert resp.status == 200
            assert resp.headers["X-Sample-Rate"] == "24000"
            assert await resp.read() == b"\x03\x00\x03\x00\x04\x00"
    assert model.closed.is_set()
    assert effect.close.is_set() and effect.flushes == 2
    async with client.post("/synthesize", json={"voice": "bm_daniel", "text": "Sample."}) as resp:
        assert await resp.read() == b"\x05\x00"
    assert effect.flushes == 2


async def test_pre_audio_failure_is_generic_and_daniel_works(system):
    client, _, _, effect = system
    effect.failure = 1
    async with client.post("/synthesize", json={"voice": VOICE, "text": "Synthetic."}) as resp:
        assert resp.status == 503
        payload = await resp.text()
        assert "local synthesis failed" in payload and "PRIVATE" not in payload
    assert effect.flushes == 0 and effect.close.is_set()
    async with client.post("/synthesize", json={"voice": "bm_daniel", "text": "Sample."}) as resp:
        assert resp.status == 200 and await resp.read() == b"\x05\x00"


@pytest.mark.parametrize("chunks", [[], [np.empty(0)], [np.empty(0), np.empty(0)]],
                         ids=["no-results", "empty-result", "only-empty-results"])
async def test_missing_source_audio_refuses_without_effect_tail(system, chunks, caplog):
    client, eng, model, effect = system
    model.chunks = chunks
    async with client.post("/synthesize", json={
            "voice": VOICE, "text": "PRIVATE_SYNTHETIC_SENTENCE"}) as resp:
        assert resp.status == 503
        payload = await resp.json()
        assert payload["state"] == "local synthesis failed"
        assert "PRIVATE_SYNTHETIC_SENTENCE" not in json.dumps(payload)
    await wait_for(lambda: eng._turn.done())
    assert model.closed.is_set() and effect.close.is_set()
    assert effect.feeds == 0 and effect.flushes == 0
    assert "PRIVATE_SYNTHETIC_SENTENCE" not in caplog.text
    async with client.post("/synthesize", json={"voice": "bm_daniel", "text": "Sample."}) as resp:
        assert resp.status == 200 and await resp.read() == b"\x05\x00"


@pytest.mark.parametrize("chunks", [[np.zeros(3)], [np.empty(0), np.ones(3), np.empty(0)]],
                         ids=["silent-samples", "empty-chunks-around-audio"])
async def test_nonempty_source_audio_still_streams_and_flushes(system, chunks):
    client, _, model, effect = system
    model.chunks = chunks
    async with client.post("/synthesize", json={"voice": VOICE, "text": "Synthetic."}) as resp:
        assert resp.status == 200
        assert await resp.read() == b"\x03\x00\x04\x00"
    assert model.closed.is_set() and effect.close.is_set()
    assert effect.feeds == 1 and effect.flushes == 1


async def test_short_source_audio_buffered_until_flush_still_succeeds(system):
    client, _, model, effect = system
    model.chunks = [np.ones(1)]
    effect.buffer_until_flush = True
    async with client.post("/synthesize", json={"voice": VOICE, "text": "Synthetic."}) as resp:
        assert resp.status == 200
        assert await resp.read() == b"\x04\x00"
    assert model.closed.is_set() and effect.close.is_set()
    assert effect.feeds == 1 and effect.flushes == 1


async def test_disconnect_before_first_audio_aborts_without_flush(system):
    client, eng, model, effect = system
    model.n = 200
    model.gate = threading.Event()
    req = asyncio.create_task(client.post("/synthesize", json={"voice": VOICE, "text": "Sample."}))
    await wait_for(model.entered.is_set)
    req.cancel()
    with pytest.raises(asyncio.CancelledError):
        await req
    await wait_for(lambda: effect.stop.is_set())
    model.gate.set()
    await wait_for(effect.close.is_set)
    await wait_for(lambda: eng._turn.done())
    assert model.closed.is_set() and effect.flushes == 0 and model.pulls == 1


async def test_bounded_queue_stops_pulling_when_consumer_pauses(system):
    _, eng, model, effect = system
    model.n = 200
    source = eng.stream("Sample.", VOICE, 1)
    assert await anext(source) == b"\x03\x00"
    await wait_for(lambda: model.pulls == 4)
    second = eng.stream("Second.", VOICE, 1)
    with pytest.raises(ms.VoiceNotReady, match="busy"):
        await anext(second)
    await source.aclose()
    await wait_for(effect.close.is_set)
    await wait_for(model.closed.is_set)
    assert model.pulls == 4 and effect.flushes == 0


async def test_failure_after_first_audio_terminates_without_flushing(system):
    client, _, _, effect = system
    effect.failure = 2
    async with client.post("/synthesize", json={"voice": VOICE, "text": "Synthetic."}) as resp:
        assert resp.status == 200
        chunk = await resp.content.readexactly(2)
        assert chunk == b"\x03\x00"
        with pytest.raises(ClientPayloadError):
            await resp.read()
    assert effect.flushes == 0 and effect.close.is_set()
