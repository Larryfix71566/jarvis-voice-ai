"""Mac-only synthetic Swift -> WS -> Nano proof. See services/mortimer-hearing.

The session records dispositions instead of creating an LLM, tools, TTS or a
database. The transport entry, serializer, VAD and isolated worker are real.
With --suite, the complete JarvisKit suite runs against the same server.
"""
import argparse
import asyncio
import os
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import uvicorn
from fastapi import FastAPI, WebSocket
from pipecat.frames.frames import InputTransportMessageFrame, OutputTransportMessageUrgentFrame
from pipecat.runner.types import WebSocketRunnerArguments

from jarvis.bot import bot
from jarvis.bot.pipeline import _wrap_rtvi
from jarvis.bot.route_status import voice_routes_message
from tests.evals.local_asr_dev import development_audio


def swift_command(suite):
    command = ["swift", "test", "--package-path", "macos/JarvisKit", "--disable-automatic-resolution"]
    return command if suite else command + ["--filter", "testSyntheticHearingLoopback"]


async def exercise(root, fixtures, suite=False):
    app = FastAPI()
    observed = []
    settings = SimpleNamespace(jarvis_stt_provider="local", jarvis_local_asr_dir=str(root))

    async def session(transport, *, client_messages, **kwargs):
        hearing = client_messages.local_hearing
        if not hearing.paired:
            raise RuntimeError("handshake failed")
        hearing.holder = SimpleNamespace(is_armed=lambda: False, credential_prompted=False)
        codec = transport.input()._params.serializer
        ws = transport.input()._client._websocket

        async def send(msg):
            envelope = OutputTransportMessageUrgentFrame(message=_wrap_rtvi(msg))
            await ws.send_bytes(await codec.serialize(envelope))

        async def notify():
            await send(voice_routes_message(stt=hearing, voice_route=None, tts=None))
            observed.append("ready" if hearing.ready else "revoked")

        async def push(frame):
            if frame.text.lower().strip(".!") != "good morning" or not frame.finalized:
                raise RuntimeError("unexpected public final")
            observed.append("public")
            await send({"type": "proof-public"})

        async def refuse():
            observed.append("private")
            await send({"type": "proof-private"})

        hearing.push_frame = push
        hearing.refuse = refuse
        try:
            await send(voice_routes_message(stt=hearing, voice_route=None, tts=None))
            hearing.start_listening(notify)
            async for packet in ws.iter_bytes():
                incoming = await codec.deserialize(packet)
                if isinstance(incoming, InputTransportMessageFrame):
                    if incoming.message.get("type") == "crash":
                        hearing.decoder.process.kill()
                    if incoming.message.get("type") == "typing" and not hearing.ready:
                        observed.append("typed")
                        await send({"type": "proof-typed"})
        finally:
            await hearing.close()

    @app.websocket("/ws-client")
    async def socket_entry(ws: WebSocket):
        await ws.accept()
        await bot.bot(WebSocketRunnerArguments(websocket=ws, transport_type="websocket"))

    with socket.socket() as sock, patch.object(bot, "load_settings", return_value=settings), \
            patch.object(bot, "run_session", session):
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(.01)
            env = dict(os.environ, HEARING_TEST_PORT=str(port), HEARING_TEST_FIXTURES=str(fixtures))
            proc = await asyncio.create_subprocess_exec(*swift_command(suite), env=env)
            try:
                status = await asyncio.wait_for(proc.wait(), 180)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            if status or observed != ["ready", "public", "private", "revoked", "typed"]:
                raise RuntimeError(f"loopback failed {observed}")
            print("PASS", *observed)
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("assets", type=Path)
    parser.add_argument("--suite", action="store_true", help="run every JarvisKit test")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        for name, text in [("public", "Good morning."), ("private", "What is my checking account balance?")]:
            pcm = development_audio(text, directory)
            (directory / f"{name}.pcm").write_bytes(pcm + bytes(96000))
        asyncio.run(exercise(args.assets.resolve(strict=True), directory, args.suite))
