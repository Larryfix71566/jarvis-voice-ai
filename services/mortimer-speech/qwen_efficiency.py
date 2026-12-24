"""Bounded, exact-value optimizations for the pinned mlx-audio Qwen3 engine.

Used only on the designed voice's serial worker. No weight conversion,
sampling changes, reference edits, or generated-speech cache.
"""
from __future__ import annotations


# MLX's default allocator can retain gigabytes of temporary inference buffers.
# This caps *unused* reusable buffers, never live model/decoder tensors.
CACHE_BYTES = 128 * 1024 * 1024


class _GenerationCancelled(Exception):
    pass


class _CancellableTalker:
    """Check between acoustic frames, without changing any model operation."""

    def __init__(self, talker, stop):
        self._talker, self._stop = talker, stop

    def __getattr__(self, name):
        return getattr(self._talker, name)

    def __call__(self, *args, **kwargs):
        if self._stop.is_set():
            raise _GenerationCancelled()
        return self._talker(*args, **kwargs)


class SpeakerEmbeddingCache:
    """One entry keyed by the immutable loaded reference object and rate.

    The service never mutates its reference arrays; loading another voice or
    reloading a reference gives a new object. Retain the key itself, not id(),
    so address reuse cannot return another speaker's embedding. Unlike a
    size/sum fingerprint, distinct arrays cannot collide. No disk persistence.
    """

    def __init__(self, extract):
        self.extract = extract
        self.audio = None
        self.rate = None
        self.embedding = None

    def __call__(self, audio, sr=24000):
        if audio is self.audio and sr == self.rate and self.embedding is not None:
            return self.embedding
        embedding = self.extract(audio, sr=sr)
        self.audio, self.rate, self.embedding = audio, sr, embedding
        return embedding


class EfficientQwen:
    """Keep Qwen's API while completing cleanup even on GeneratorExit.

    mlx-audio 0.6.9 resets the streaming decoder and clears the allocator at
    the normal end of generate(), outside a finally block. Client disconnect
    closes that generator at a yield, bypassing those lines. Perform cleanup
    after closing the underlying generator so its KV tensors are freed first.
    """

    def __init__(self, model, mx):
        self._model = model
        self._mx = mx
        self._speaker = SpeakerEmbeddingCache(model.extract_speaker_embedding)
        mx.set_cache_limit(CACHE_BYTES)

    def __getattr__(self, name):
        return getattr(self._model, name)

    def generate_cancellable(self, stop, **kwargs):
        # Effects overlap the next model chunk. Let a disconnect release that
        # prefetched work at the next talker step, not only the next PCM yield.
        if stop.is_set():
            return
        original = self._model.talker
        self._model.talker = _CancellableTalker(original, stop)
        try:
            try:
                yield from self.generate(**kwargs)
            except _GenerationCancelled:
                return
        finally:
            self._model.talker = original

    def generate(self, **kwargs):
        original = self._model.extract_speaker_embedding
        self._model.extract_speaker_embedding = self._speaker
        gen = None
        try:
            gen = self._model.generate(**kwargs)
            yield from gen
        finally:
            try:
                if gen is not None:
                    gen.close()
            finally:
                self._model.extract_speaker_embedding = original
                self._mx.synchronize()
                try:
                    self._model.speech_tokenizer.decoder.reset_streaming_state()
                finally:
                    self._mx.clear_cache()


def prepare(model, model_dir=None):
    # These hooks belong to the pinned Qwen implementation. Do not apply a
    # guessed adaptation if a different model is installed in a designed folder.
    from mlx_audio.tts.models.qwen3_tts.qwen3_tts import Model
    import mlx.core as mx

    if isinstance(model, Model):
        from qwen_embedding import install

        install(model, model_dir, mx)
        result = EfficientQwen(model, mx)
    else:
        result = model
    # The loader is lazy so an installed mapped table never needs to be
    # materialized in Metal. Preserve ready-means-loaded for every other weight.
    mx.eval(model.parameters())
    mx.clear_cache()
    return result
