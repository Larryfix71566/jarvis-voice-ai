"""WS-44: hearing with macOS's own recogniser, against a stand-in helper that
speaks the same pipe protocol. The real one needs a Mac; see
tests/evals/apple_hearing_replay.py."""
from __future__ import annotations

import asyncio
import sys

import pytest

pytest.importorskip("pipecat")
from pipecat.frames.frames import (  # noqa: E402
    InterimTranscriptionFrame, TranscriptionFrame,
    VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame,
)

from jarvis.bot import apple_hearing as ah  # noqa: E402
from jarvis.bot.route_status import voice_routes_message  # noqa: E402
from jarvis.config import Settings  # noqa: E402

# Answers F with how many bytes it heard; "die"/"mute"/"refuse" misbehave.
FAKE = r"""
import json, struct, sys
mode = sys.argv[1]
def say(**m): print(json.dumps(m), flush=True)
if mode == "refuse": say(error="not_installed"); sys.exit(1)
say(ready=True)
heard = 0
while head := sys.stdin.buffer.read(5):
    kind, value = head[:1], struct.unpack(">I", head[1:])[0]
    if kind == b"A":
        body = sys.stdin.buffer.read(value); heard += len(body)
        if mode == "die": sys.exit(1)
        if mode == "talk": say(part="early words")
    elif mode == "mute": pass
    else:
        say(done=value, text="" if mode == "empty" else f"heard {heard}"); heard = 0
"""


def _service(mode="normal", **kw):
    svc = ah.AppleSpeechSTTService(command=[sys.executable, "-c", FAKE, mode], **kw)
    svc.out = []

    async def push(frame, direction=None):
        svc.out.append(frame)

    svc.push_frame = push
    svc.start_ttfb_metrics = svc.stop_ttfb_metrics = _nothing
    svc.create_task = lambda coro, name=None: asyncio.create_task(coro)
    svc.cancel_task = _cancel
    return svc


async def _nothing(*args, **kwargs):
    return None


async def _cancel(task, timeout=None):
    task.cancel()


async def _hear(svc, *chunks):
    for chunk in chunks:
        async for _ in svc.run_stt(chunk):
            pass


async def _start(svc):
    await svc._launch()
    return svc


async def _talk(svc):
    await svc._handle_vad_user_started_speaking(VADUserStartedSpeakingFrame(start_secs=0.2))


async def _pause(svc):
    await svc._handle_vad_user_stopped_speaking(VADUserStoppedSpeakingFrame(stop_secs=2.5))


async def _until(condition, seconds=5.0):
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.01)


def _finals(svc):
    return [f for f in svc.out if type(f) is TranscriptionFrame]


async def test_one_utterance_is_one_finished_transcript():
    svc = await _start(_service())
    try:
        await _talk(svc)
        await _hear(svc, b"\0" * 1000, b"\0" * 1000)
        await _pause(svc)
        await _until(lambda: _finals(svc))
        assert [(f.text, f.finalized) for f in _finals(svc)] == [("heard 2000", True)]
    finally:
        await svc._close()


async def test_only_speech_and_a_short_lead_in_are_recognised():
    svc = await _start(_service())
    try:
        chunk = b"\0" * 1024
        await _hear(svc, *[chunk] * 200)  # 6.4 s of nobody talking
        await _talk(svc)
        await _hear(svc, chunk)
        await _pause(svc)
        await _hear(svc, *[chunk] * 5)    # quiet again: not sent
        await _talk(svc)
        await _pause(svc)
        await _until(lambda: len(_finals(svc)) == 2)
        first, second = (int(f.text.split()[1]) for f in _finals(svc))
        assert ah.LEAD_IN_BYTES <= first <= ah.LEAD_IN_BYTES + 2 * len(chunk)
        assert second == 5 * len(chunk)   # the lead-in of the next one, once
    finally:
        await svc._close()


async def test_early_words_only_while_someone_is_talking():
    svc = await _start(_service("talk"))
    try:
        await _talk(svc)
        await _hear(svc, b"\0" * 100)
        await _until(lambda: svc.out)
        assert isinstance(svc.out[0], InterimTranscriptionFrame)
        svc.out.clear()
        await _hear(svc, b"\0" * 100)
        await _pause(svc)                 # the early word is still on its way
        await _until(lambda: _finals(svc))
        assert not [f for f in svc.out if isinstance(f, InterimTranscriptionFrame)]
    finally:
        await svc._close()


async def test_a_noise_with_no_words_sends_nothing():
    svc = await _start(_service("empty"))
    try:
        await _talk(svc)
        await _hear(svc, b"\0" * 100)
        await _pause(svc)
        await _until(lambda: svc._answered == 1)
        assert svc.out == []
    finally:
        await svc._close()


async def test_a_helper_that_keeps_dying_is_restarted_then_reported_once():
    svc = _service("die")
    said, shown = [], []

    async def lost(sentence):
        said.append(sentence)

    async def changed():
        shown.append(svc.ready)

    svc.on_lost, svc.on_change = lost, changed
    await _start(svc)
    try:
        for _ in range(ah.MAX_RESTARTS + 1):
            assert svc.ready
            process = svc._process
            await _talk(svc)
            await _hear(svc, b"\0" * 100)
            await _until(lambda: svc._process is not process)
            await _until(lambda: svc.ready or said)
        assert said == [ah.UNAVAILABLE_MESSAGE] and shown == [False]
        await _talk(svc)                  # still deaf: not repeated every time
        assert len(said) == 1
    finally:
        await svc._close()


async def test_a_silent_helper_is_noticed_and_replaced(monkeypatch):
    monkeypatch.setattr(ah, "FINISH_TIMEOUT_S", 0.1)
    svc = await _start(_service("mute"))
    try:
        process = svc._process
        await _talk(svc)
        await _hear(svc, b"\0" * 100)
        await _pause(svc)
        await _until(lambda: svc._process is not None and svc._process is not process and svc.ready)
    finally:
        await svc._close()


@pytest.mark.parametrize("make", [
    lambda: _service("refuse"),
    lambda: ah.AppleSpeechSTTService(helper="/nonexistent/helper"),
])
async def test_an_unusable_helper_is_reported_and_never_replaced_by_a_cloud(make):
    svc = make()
    said = []

    async def lost(sentence):
        said.append(sentence)

    svc.on_lost = lost
    await svc._launch()
    try:
        assert not svc.ready
        message = voice_routes_message(stt=svc, voice_route=None, tts=None)
        assert message["hearing"]["where"] == "unknown"
        assert message["summary"].startswith("Hearing is not available on this Mac. Type or reconnect.")
        await svc._tell()
        await svc._tell()
        assert said == [ah.UNAVAILABLE_MESSAGE]
    finally:
        await svc._close()


async def test_ready_hearing_is_shown_as_on_this_mac():
    svc = await _start(_service())
    try:
        hearing = voice_routes_message(stt=svc, voice_route=None, tts=None)["hearing"]
        assert hearing == {"where": "local", "on_this_mac": True, "provider": "Apple",
                           "detail": "macOS speech recognition"}
    finally:
        await svc._close()


async def test_closing_ends_the_helper():
    svc = await _start(_service())
    process = svc._process
    await svc._close()
    assert process.returncode is not None and not svc.ready


def test_the_helper_runs_without_network_and_gets_the_fixed_words():
    command = ah.AppleSpeechSTTService(terms=["Mortimer"])._command
    assert command[0] == "/usr/bin/sandbox-exec" and "(deny network*)" in command[2]
    assert command[-2:] == ["--terms", '["Mortimer"]']


def test_no_words_reach_the_log():
    source = open(ah.__file__, encoding="utf-8").read()
    for line in source.splitlines():
        if "logger." in line:
            assert "text" not in line and "message[" not in line.replace("message['error']", "")


def test_apple_hearing_needs_no_deepgram_key(monkeypatch):
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    assert Settings(_env_file=None, jarvis_stt_provider="apple").deepgram_api_key == ""
