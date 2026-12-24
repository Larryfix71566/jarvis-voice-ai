"""Exact conditioning reuse, cancelled-generator cleanup, and lazy startup."""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

SERVICE = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SERVICE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


eff = load("efficiency_under_test", "qwen_efficiency.py")
ms = load("efficiency_service_under_test", "mortimer_speech.py")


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
