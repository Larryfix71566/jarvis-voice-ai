"""Exact conditioning reuse, cancelled-generator cleanup, and lazy startup."""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import struct
import threading
from types import SimpleNamespace
from contextlib import contextmanager

import numpy as np
import pytest

SERVICE = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SERVICE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


eff = load("efficiency_under_test", "qwen_efficiency.py")
ms = load("efficiency_service_under_test", "mortimer_speech.py")
emb = load("embedding_under_test", "qwen_embedding.py")


def test_embedding_is_exact_bounded_and_keyed_by_reference_identity_and_rate():
    calls = []

    def extract(audio, sr=24000):
        result = object()
        calls.append((audio, sr, result))
        return result

    cache = eff.SpeakerEmbeddingCache(extract)
    # Same length/sum, distinct content: must never share a speaker embedding.
    a, b = [1, 2], [2, 1]
    first = cache(a)
    assert cache(a) is first
    assert len(calls) == 1
    second = cache(b)
    assert second is not first
    assert cache(b, 16000) is not second
    assert cache(a) is not first  # one entry, not an ever-growing voice cache
    assert len(calls) == 4


def test_embedding_failure_does_not_poison_cache():
    good, bad = object(), object()

    def extract(audio, sr=24000):
        if audio is bad:
            raise ValueError("bad reference")
        return object()

    cache = eff.SpeakerEmbeddingCache(extract)
    first = cache(good)
    with pytest.raises(ValueError):
        cache(bad)
    assert cache(good) is first


class Model:
    def __init__(self, events, fail=False):
        self.events = events
        self.fail = fail
        self.calls = []
        self.embeddings = []
        self.embedding = object()
        self.speech_tokenizer = SimpleNamespace(decoder=SimpleNamespace(
            reset_streaming_state=lambda: events.append("reset")))

    def extract_speaker_embedding(self, audio, sr=24000):
        self.embeddings.append((audio, sr))
        return self.embedding

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        assert self.extract_speaker_embedding(kwargs["ref_audio"]) is self.embedding
        try:
            yield b"unchanged first chunk"
            if self.fail:
                raise RuntimeError("inference failed")
            yield b"unchanged second chunk"
        finally:
            self.events.append("closed")


def wrapped(fail=False):
    events = []
    model = Model(events, fail)
    mx = SimpleNamespace(set_cache_limit=lambda n: events.append(("limit", n)),
                         synchronize=lambda: events.append("sync"),
                         clear_cache=lambda: events.append("clear"))
    return eff.EfficientQwen(model, mx), model, events


@pytest.mark.parametrize("finish", ["exhaust", "cancel", "error"])
def test_generator_cleanup_after_model_frame_release_and_exact_kwargs(finish):
    engine, model, events = wrapped(fail=finish == "error")
    original = model.extract_speaker_embedding
    ref = object()
    kwargs = dict(text="Novel sentence.", ref_audio=ref, ref_text="local reference",
                  temperature=.7, top_k=30, stream=True, streaming_interval=.32)
    gen = engine.generate(**kwargs)
    assert next(gen) == b"unchanged first chunk"
    if finish == "exhaust":
        assert list(gen) == [b"unchanged second chunk"]
    elif finish == "cancel":
        gen.close()
    else:
        with pytest.raises(RuntimeError, match="inference failed"):
            next(gen)
    assert events == [("limit", eff.CACHE_BYTES), "closed", "sync", "reset", "clear"]
    assert model.extract_speaker_embedding == original
    assert model.calls == [kwargs]
    assert engine.speech_tokenizer is model.speech_tokenizer


def test_reference_reuse_survives_cancel_but_different_voice_recomputes():
    engine, model, _ = wrapped()
    ref = object()
    gen = engine.generate(ref_audio=ref)
    next(gen)
    gen.close()
    assert len(list(engine.generate(ref_audio=ref))) == 2
    assert model.embeddings == [(ref, 24000)]
    other = object()
    list(engine.generate(ref_audio=other))
    assert model.embeddings == [(ref, 24000), (other, 24000)]


def test_decoder_cleanup_failure_still_releases_allocator_and_restores_method():
    engine, model, events = wrapped()
    original = model.extract_speaker_embedding

    def fail_reset():
        raise RuntimeError("decoder reset failed")

    model.speech_tokenizer.decoder.reset_streaming_state = fail_reset
    gen = engine.generate(ref_audio=object())
    next(gen)
    with pytest.raises(RuntimeError, match="decoder reset failed"):
        gen.close()
    assert events[-1] == "clear"
    assert model.extract_speaker_embedding == original


def test_main_discovers_without_loading_and_keeps_selected_voice_warm_api(monkeypatch, tmp_path):
    asset = tmp_path / "model"
    asset.touch()
    monkeypatch.setattr(ms, "model_paths", lambda: (asset, asset))
    voice = ms.DesignedVoice("designed:jarvis", "fake", asset, "reference", "english", "")
    monkeypatch.setattr(ms, "discover_designed_voices", lambda _: {voice.voice: voice})
    model_loads = []
    model = SimpleNamespace()
    monkeypatch.setattr(ms, "_default_load_model", lambda path: model_loads.append(path) or model)
    monkeypatch.setattr(ms, "_default_load_reference", lambda _: object())
    monkeypatch.setattr(ms, "KokoroEngine", lambda *_: SimpleNamespace(
        voices=lambda: ["bm_daniel"], name="fake-kokoro"))

    def run_app(app, **kwargs):
        async def exercise():
            app.freeze()
            await app.startup()
            engine = app[ms.ENGINE_KEY]
            assert not model_loads
            assert engine.designed_states() == {voice.voice: "cold"}
            assert engine.warm(voice.voice) == "loading"
            for _ in range(200):
                if engine.designed_states()[voice.voice] == "ready":
                    break
                await asyncio.sleep(.005)
            assert engine.designed_states()[voice.voice] == "ready"
            assert model_loads == ["fake"]
            await app.cleanup()
        asyncio.run(exercise())

    monkeypatch.setattr(ms.web, "run_app", run_app)
    assert ms.main([]) == 0


def checkpoint(path, values, dtype="F32", **overrides):
    tensor = dict(dtype=dtype, shape=list(values.shape), data_offsets=[0, values.nbytes])
    tensor.update(overrides)
    header = json.dumps({emb.KEY: tensor}).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header + values.tobytes())
    return path


@pytest.mark.parametrize("dtype,numpy_dtype", [("F32", np.float32), ("F16", np.float16)])
def test_mapped_embedding_exact_rows_and_owned_output_survives_close(tmp_path, dtype, numpy_dtype):
    values = np.arange(96, dtype=numpy_dtype).reshape(24, 4)
    path = checkpoint(tmp_path / "model.safetensors", values, dtype)
    mapped = emb.MappedEmbedding(path, values.shape, numpy_dtype, np)
    ids = np.array([[23, 0, 7, 7], [2, 12, 1, 8]], dtype=np.int32)
    output = mapped(ids)
    assert output.dtype == values.dtype
    np.testing.assert_array_equal(output, values[ids])
    assert not mapped._data.flags.writeable
    np.testing.assert_array_equal(mapped(np.array([], dtype=np.int32)), values[[]])
    with pytest.raises(ValueError, match="integers"):
        mapped(np.array([1.5]))
    with pytest.raises(IndexError):
        mapped(np.array([24]))
    mapped.close()
    np.testing.assert_array_equal(output, values[ids])
    with pytest.raises(RuntimeError, match="closed"):
        mapped(ids)
    mapped.close()  # idempotent, including destructor after explicit close


def test_mapped_bf16_reinterprets_original_bits_without_numeric_conversion(tmp_path):
    values = np.array([[0x3f80, 0x8000], [0x7f80, 0x7fc1], [0xbf80, 0x0001]], dtype="<u2")
    path = checkpoint(tmp_path / "model.safetensors", values, "BF16")
    marker = object()
    calls = []

    def array(data):
        assert data.dtype == np.uint16
        def view(dtype):
            calls.append(dtype)
            return data.copy()
        return SimpleNamespace(view=view)

    mx = SimpleNamespace(bfloat16=marker, array=array)
    mapped = emb.MappedEmbedding(path, values.shape, marker, mx)
    try:
        np.testing.assert_array_equal(mapped(np.array([[2, 0, 1]])), values[[[2, 0, 1]]])
        assert calls == [marker]
    finally:
        mapped.close()


@pytest.mark.parametrize("overrides", [
    {"shape": [1, 8]}, {"dtype": "F16"}, {"data_offsets": [0, 33]},
    {"data_offsets": [-1, 31]}, {"data_offsets": [1, 33]},
])
def test_mapped_embedding_refuses_layout_or_range_mismatch(tmp_path, overrides):
    values = np.arange(8, dtype=np.float32).reshape(2, 4)
    path = checkpoint(tmp_path / "model.safetensors", values, **overrides)
    with pytest.raises(ValueError):
        emb.MappedEmbedding(path, values.shape, np.float32, np)


@pytest.mark.parametrize("raw", [b"x", struct.pack("<Q", 2**60), struct.pack("<Q", 8) + b"bad-json"])
def test_mapped_embedding_rejects_incomplete_or_invalid_header(tmp_path, raw):
    path = tmp_path / "model.safetensors"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        emb.MappedEmbedding(path, (2, 4), np.float32, np)


def test_embedding_checkpoint_change_is_detected_before_next_lookup(tmp_path):
    values = np.arange(8, dtype=np.float32).reshape(2, 4)
    path = checkpoint(tmp_path / "model.safetensors", values)
    mapped = emb.MappedEmbedding(path, values.shape, np.float32, np)
    try:
        with path.open("ab") as f:
            f.write(b"changed")
        with pytest.raises(RuntimeError, match="checkpoint changed"):
            mapped(np.array([0]))
    finally:
        mapped.close()


def test_embedding_install_keeps_native_weights_for_unsupported_layout(tmp_path):
    native = SimpleNamespace(weight=np.zeros((2, 4), dtype=np.float32))
    model = SimpleNamespace(talker=SimpleNamespace(model=SimpleNamespace(text_embedding=native)))
    assert not emb.install(model, "remote/model", np)
    assert not emb.install(model, tmp_path, np)  # no compatible checkpoint
    assert model.talker.model.text_embedding is native
    checkpoint(tmp_path / "model.safetensors", native.weight)
    native.scales = object()  # a quantized embedding must remain with its native implementation
    assert not emb.install(model, tmp_path, np)
    del native.scales
    assert emb.install(model, tmp_path, np)
    model.talker.model.text_embedding.close()


async def pipeline_engine(tmp_path, model, effects):
    voice = ms.DesignedVoice("designed:jarvis", "fake", tmp_path / "ref.wav",
                             "reference", "english", "", ms.FULL_ISOLATION)
    engine = ms.DesignedVoiceEngine({voice.voice: voice}, load_model=lambda _: model,
                                   load_reference=lambda _: object(), load_isolation=lambda _: effects)
    engine.warm(voice.voice)
    for _ in range(200):
        if engine.states()[voice.voice] == "ready":
            return engine
        await asyncio.sleep(.005)
    raise AssertionError("fake engine did not load")


class PipelineEffects:
    def __init__(self, model_entered, effect_entered):
        self.model_entered, self.effect_entered = model_entered, effect_entered
        self.active = False
        self.closed = False
        self.flushed = False
        self.thread_names = []
        self.first_done = threading.Event()

    @contextmanager
    def stream(self, stop):
        self.stop = stop
        try:
            yield self
        finally:
            assert not self.active
            self.closed = True

    def feed(self, audio):
        assert not self.active
        self.active = True
        try:
            self.thread_names.append(threading.current_thread().name)
            if int(audio[0]) == 2:
                self.effect_entered.set()
                # Later chunks overlap, after first PCM has been prioritized.
                assert self.model_entered.wait(1), "model did not overlap effects"
            if not self.stop.is_set():
                yield bytes([int(audio[0]), 0])
        finally:
            self.active = False
            if int(audio[0]) == 1:
                self.first_done.set()

    def finish(self):
        assert not self.active
        self.flushed = True
        yield b"tail"


@pytest.mark.parametrize("fail_model", [False, True])
async def test_effects_overlap_model_in_order_and_drain_before_error_or_close(tmp_path, fail_model):
    model_entered, effect_entered = threading.Event(), threading.Event()
    effects = PipelineEffects(model_entered, effect_entered)
    closed = threading.Event()

    def generate(**kwargs):
        try:
            yield SimpleNamespace(audio=[1.0], sample_rate=24000)
            assert effects.first_done.is_set(), "first PCM lost priority to model prefetch"
            yield SimpleNamespace(audio=[2.0], sample_rate=24000)
            model_entered.set()
            assert effect_entered.wait(1)
            if fail_model:
                raise RuntimeError("model failed with preceding effects still running")
            yield SimpleNamespace(audio=[3.0], sample_rate=24000)
        finally:
            closed.set()

    engine = await pipeline_engine(tmp_path, SimpleNamespace(generate=generate), effects)
    stream = engine.stream("Synthetic.", "designed:jarvis", 1.)
    try:
        assert await anext(stream) == b"\x01\x00"
        assert await anext(stream) == b"\x02\x00"
        if fail_model:
            with pytest.raises(ms.VoiceNotReady):
                await anext(stream)
            assert not effects.flushed
        else:
            assert [pcm async for pcm in stream] == [b"\x03\x00", b"tail"]
            assert effects.flushed
        assert effects.closed and closed.is_set()
        assert set(effects.thread_names) == {"designed-effects_0"}
    finally:
        await stream.aclose()
        await asyncio.wait_for(asyncio.shield(engine._turn), 2)
        engine.shutdown()


async def test_cancel_joins_effects_before_reset_and_discards_prefetched_chunk(tmp_path):
    entered = threading.Event()
    closed = threading.Event()
    state = {"active": False, "feeds": 0, "pulls": 0, "flushed": False}

    @contextmanager
    def effect_stream(stop):
        def feed(audio):
            state["feeds"] += 1
            if state["feeds"] == 1:
                return iter([b"first"])
            state["active"] = True
            entered.set()
            assert stop.wait(1), "test did not cancel"
            state["active"] = False
            return iter(())
        def finish():
            state["flushed"] = True
            return iter(())
        try:
            yield SimpleNamespace(feed=feed, finish=finish)
        finally:
            assert not state["active"]
            closed.set()

    def generate(**kwargs):
        for _ in range(10):
            state["pulls"] += 1
            yield SimpleNamespace(audio=[1.], sample_rate=24000)

    engine = await pipeline_engine(tmp_path, SimpleNamespace(generate=generate),
                                   SimpleNamespace(stream=effect_stream))
    stream = engine.stream("Synthetic.", "designed:jarvis", 1.)
    assert await anext(stream) == b"first"
    request = asyncio.create_task(anext(stream))
    try:
        for _ in range(200):
            if entered.is_set() and state["pulls"] == 3:
                break
            await asyncio.sleep(.005)
        assert entered.is_set()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        await asyncio.wait_for(asyncio.shield(engine._turn), 2)
        assert closed.is_set() and not state["flushed"]
        assert state["feeds"] == 2 and state["pulls"] == 3
    finally:
        await stream.aclose()
        engine.shutdown()


@pytest.mark.parametrize("cancel", [False, True])
def test_acoustic_step_cancellation_restores_model_and_runs_cleanup(cancel):
    engine, model, events = wrapped()
    stop = threading.Event()
    calls = []
    original = model.talker = lambda value: calls.append(value) or value

    def generate(**kwargs):
        yield model.talker(b"first")
        if cancel:
            stop.set()
        yield model.talker(b"second")

    model.generate = generate
    output = list(engine.generate_cancellable(stop, ref_audio=object()))
    assert output == ([b"first"] if cancel else [b"first", b"second"])
    assert calls == output
    assert model.talker is original
    assert events[-3:] == ["sync", "reset", "clear"]


def test_already_cancelled_inference_does_not_enter_model():
    engine, model, _ = wrapped()
    stop = threading.Event()
    stop.set()
    assert list(engine.generate_cancellable(stop)) == []
    assert model.calls == []
