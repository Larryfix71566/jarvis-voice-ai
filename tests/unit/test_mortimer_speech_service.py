"""WS-44 item E: request handling of services/mortimer-speech with a fake
engine. Skips cleanly when aiohttp is absent; never needs Kokoro."""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("aiohttp")
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

PATH = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech" / "mortimer_speech.py"
spec = importlib.util.spec_from_file_location("mortimer_speech", PATH)
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)


class FakeEngine:
    name = "fake"

    def __init__(self, chunks=None, fail=False):
        self.chunks = chunks if chunks is not None else [b"\x01\x00" * 10, b"\x02\x00" * 10]
        self.fail = fail
        self.calls = []
        self.closed = False

    def voices(self):
        return ["bm_a", "bf_b"]

    async def stream(self, text, voice, speed):
        self.calls.append((text, voice, speed))
        try:
            if self.fail:
                raise RuntimeError("boom")
            for c in self.chunks:
                yield c
        finally:
            self.closed = True


async def _client(engine):
    client = TestClient(TestServer(ms.make_app(engine)))
    await client.start_server()
    return client


async def test_health_and_voices():
    c = await _client(FakeEngine())
    try:
        r = await c.get("/health")
        assert (await r.json()) == {"ok": True, "engine": "fake", "sample_rate": 24000}
        r = await c.get("/voices")
        assert (await r.json())["voices"] == ["bm_a", "bf_b"]
    finally:
        await c.close()


async def test_synthesize_streams_raw_pcm_with_rate_header():
    eng = FakeEngine()
    c = await _client(eng)
    try:
        r = await c.post("/synthesize", json={"text": "Hi.", "voice": "bm_a"})
        assert r.status == 200
        assert r.headers["X-Sample-Rate"] == "24000"
        assert await r.read() == b"\x01\x00" * 10 + b"\x02\x00" * 10
        assert eng.calls == [("Hi.", "bm_a", 1.0)]
        assert eng.closed
    finally:
        await c.close()


@pytest.mark.parametrize("body", [
    {"voice": "bm_a"},
    {"text": "  ", "voice": "bm_a"},
    {"text": "hi"},
    {"text": "hi", "voice": "nope"},
    {"text": "hi", "voice": "bm_a", "speed": 9},
    {"text": "hi", "voice": "bm_a", "speed": "fast"},
    {"text": "x" * 6000, "voice": "bm_a"},
    ["not", "an", "object"],
])
async def test_bad_requests_are_400_and_never_reach_the_engine(body):
    eng = FakeEngine()
    c = await _client(eng)
    try:
        r = await c.post("/synthesize", json=body)
        assert r.status == 400
        assert (await r.json())["ok"] is False
        assert eng.calls == []
    finally:
        await c.close()


async def test_invalid_json_is_400():
    c = await _client(FakeEngine())
    try:
        r = await c.post("/synthesize", data=b"{not json")
        assert r.status == 400
    finally:
        await c.close()


async def test_engine_failure_before_audio_is_500():
    c = await _client(FakeEngine(fail=True))
    try:
        r = await c.post("/synthesize", json={"text": "hi", "voice": "bm_a"})
        assert r.status == 500
        assert "boom" in (await r.json())["error"]
    finally:
        await c.close()


async def test_empty_engine_output_is_500():
    c = await _client(FakeEngine(chunks=[]))
    try:
        r = await c.post("/synthesize", json={"text": "hi", "voice": "bm_a"})
        assert r.status == 500
    finally:
        await c.close()


async def test_client_hangup_stops_the_engine():
    class Endless(FakeEngine):
        async def stream(self, text, voice, speed):
            try:
                while True:
                    yield b"\x01\x00" * 1000
                    await asyncio.sleep(0.005)
            finally:
                self.closed = True

    eng = Endless()
    c = await _client(eng)
    try:
        r = await c.post("/synthesize", json={"text": "hi", "voice": "bm_a"})
        await r.content.read(100)
        r.close()  # hang up mid-stream (barge-in)
        for _ in range(100):
            if eng.closed:
                break
            await asyncio.sleep(0.02)
        assert eng.closed
    finally:
        await c.close()


def test_host_is_loopback_and_port_is_the_reserved_one():
    assert ms.HOST == "127.0.0.1"
    assert ms.DEFAULT_PORT == 7863


def test_language_follows_voice_prefix():
    assert ms.lang_for_voice("bm_george") == "en-gb"
    assert ms.lang_for_voice("am_adam") == "en-us"
