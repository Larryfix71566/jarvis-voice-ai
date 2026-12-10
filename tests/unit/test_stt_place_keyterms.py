"""The public Flux recognizer receives only the fixed project vocabulary."""
from jarvis.bot import pipeline as bp
from tests.integration import test_bot_wiring as wiring

runtime = wiring.runtime
fakes = wiring.fakes


def test_external_recognizer_never_reads_place_memories(runtime, fakes, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("read personal places for cloud STT")
    monkeypatch.setattr("jarvis.memory.list_facts", forbidden)
    seen = []
    class Capture(wiring.FakeSTT):
        def __init__(self, *args, settings, **kwargs):
            super().__init__(*args, settings=settings, **kwargs)
            seen.extend(settings.keyterm)
    monkeypatch.setattr(bp, "DeepgramFluxSTTService", Capture)
    bp.build_pipeline(wiring.FakeTransport(), runtime)
    assert seen == bp.STT_KEYTERMS
