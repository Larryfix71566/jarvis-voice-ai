#!/usr/bin/env python3
"""WS-44: which hearing gets your words right? Read ten sentences once; the same
recording goes to each recogniser and the words are scored.

  Apple     built into macOS, on this Mac (services/mortimer-hearing/setup_apple.sh)
  Nano      Cohere Nano on this Mac, when --nano names its installed folder
  Deepgram  the cloud service Mortimer uses today, only with --cloud: it unlocks
            the stored Deepgram key and costs about one cent on that account

Run it yourself in Terminal, which asks for the microphone once:
    python scripts/compare_hearing.py [--cloud] [--nano FOLDER]
Recordings live in a private temporary folder and are deleted at the end.
"""
from __future__ import annotations

import argparse
import asyncio
import difflib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HEARING = ROOT / "services/mortimer-hearing"
OFFLINE = ("/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)")
SENTENCES = [
    "Mortimer, what's the weather going to be tomorrow afternoon?",
    "Put that on the other display, please.",
    "Remind me at nine thirty to call the pharmacy.",
    "Switch to Opus and tell me which model you are using.",
    "Ask the developer to check why the Jarvis voice is slow.",
    "Stop, that's not what I meant.",
    "What did Fable and Claude say about the self-edit plan?",
    "Read me the last three messages from my inbox.",
    "Yes, go ahead.",
    "Bring the results back to the main window and open the voice page.",
]
_NUMBERS = {"nine": "9", "thirty": "30", "three": "3", "930": "9 30"}

RECORDER = """
import AVFoundation
let engine = AVAudioEngine(); let input = engine.inputNode; let from = input.outputFormat(forBus: 0)
let to = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
guard from.sampleRate > 0, let mono = AVAudioFormat(standardFormatWithSampleRate: from.sampleRate, channels: 1),
      let converter = AVAudioConverter(from: mono, to: to) else { exit(3) }
input.installTap(onBus: 0, bufferSize: 4096, format: from) { buffer, _ in
    guard let one = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: buffer.frameLength),
          let out = AVAudioPCMBuffer(pcmFormat: to, frameCapacity: 8192) else { return }
    one.frameLength = buffer.frameLength
    memcpy(one.floatChannelData![0], buffer.floatChannelData![0], Int(buffer.frameLength) * 4)
    var given = false
    converter.convert(to: out, error: nil) { _, status in
        if given { status.pointee = .noDataNow; return nil }
        given = true; status.pointee = .haveData; return one }
    FileHandle.standardOutput.write(Data(bytes: out.int16ChannelData![0], count: Int(out.frameLength) * 2))
}
try engine.start(); _ = readLine(); engine.stop()
"""


def words(text: str) -> list[str]:
    text = re.sub(r"(\d):(\d)", r"\1 \2", text.lower()).replace("'", "").replace("-", " ")
    found = re.findall(r"[a-z0-9]+", text)
    return " ".join(_NUMBERS.get(word, word) for word in found).split()


def score(said: str, heard: str) -> tuple[int, int]:
    """(word mistakes, words said): wrong, missing and extra words all count."""
    a, b = words(said), words(heard)
    mistakes = sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2
                   in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
                   if op != "equal")
    return mistakes, len(a)


def record(folder: Path) -> list[bytes]:
    source, recorder = folder / "main.swift", folder / "recorder"
    source.write_text(RECORDER)
    subprocess.run(["xcrun", "swiftc", str(source), "-o", str(recorder)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    clips = []
    print("\nSit where you usually sit. For each line: press Return, read it aloud, press Return.\n")
    for number, sentence in enumerate(SENTENCES, 1):
        input(f"{number:2}/{len(SENTENCES)}  {sentence}\n       Return to start... ")
        with open(folder / f"{number}.pcm", "w+b") as sound:
            process = subprocess.Popen([str(recorder)], stdin=subprocess.PIPE, stdout=sound,
                                       stderr=subprocess.DEVNULL)
            input("       Speak now, then Return... ")
            time.sleep(0.4)
            process.communicate(b"\n", timeout=10)
            sound.seek(0)
            clips.append(sound.read())
        if not any(clips[-1]):
            raise SystemExit("\nNo sound was recorded. Allow Terminal to use the microphone in System "
                             "Settings > Privacy & Security > Microphone, then run this again.")
    return clips


async def apple(clips: list[bytes]) -> list[str]:
    from jarvis.bot.apple_hearing import HELPER
    from jarvis.bot.pipeline import STT_KEYTERMS
    process = await asyncio.create_subprocess_exec(
        *OFFLINE, str(HELPER), "--terms", json.dumps(STT_KEYTERMS), stdin=-1, stdout=-1, stderr=-3)
    if not json.loads(await process.stdout.readline() or b"{}").get("ready"):
        raise SystemExit("Apple hearing is not ready; run services/mortimer-hearing/setup_apple.sh")
    heard = []
    for number, clip in enumerate(clips):
        for i in range(0, len(clip), 32000):
            part = clip[i:i + 32000]
            process.stdin.write(b"A" + struct.pack(">I", len(part)) + part)
        process.stdin.write(b"F" + struct.pack(">I", number))
        while "done" not in (message := json.loads(await process.stdout.readline())):
            pass
        heard.append(message["text"])
    process.stdin.close()
    await process.wait()
    return heard


async def nano(clips: list[bytes], folder: Path) -> list[str]:
    process = await asyncio.create_subprocess_exec(
        *OFFLINE, str(folder / "nano-env/bin/python"), "-I", "-B", "-u", str(HEARING / "worker.py"),
        str(folder / "nano"), stdin=-1, stdout=-1, stderr=-3,
        env={"PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1"})
    if json.loads(await process.stdout.readline() or b"null") != "ready":
        raise SystemExit("Nano is not ready in the folder given to --nano")
    heard = []
    for clip in clips:
        process.stdin.write(struct.pack(">I", len(clip)) + clip)
        heard.append(json.loads(await process.stdout.readline()))
    process.kill()
    await process.wait()
    return heard


async def deepgram(clips: list[bytes], key: str) -> list[str]:
    """The same model and word list the bot uses, at speaking speed."""
    from urllib.parse import urlencode

    from websockets.asyncio.client import connect

    from jarvis.bot.pipeline import STT_KEYTERMS
    url = "wss://api.deepgram.com/v2/listen?" + urlencode(
        [("model", "flux-general-en"), ("encoding", "linear16"), ("sample_rate", 16000)]
        + [("keyterm", term) for term in STT_KEYTERMS])

    async def one(clip: bytes) -> str:
        turns: dict[int, str] = {}
        async with connect(url, additional_headers={"Authorization": f"Token {key}"}) as socket:
            async def listen():
                async for raw in socket:
                    message = json.loads(raw)
                    if message.get("type") == "TurnInfo" and message.get("transcript"):
                        turns[message.get("turn_index", 0)] = message["transcript"]

            listener = asyncio.create_task(listen())
            sound = clip + bytes(64000)
            for i in range(0, len(sound), 2560):
                await socket.send(sound[i:i + 2560])
                await asyncio.sleep(0.08)
            await socket.send(json.dumps({"type": "CloseStream"}))
            await asyncio.wait([listener], timeout=3)
            listener.cancel()
        return " ".join(turns[index] for index in sorted(turns))

    return [await one(clip) for clip in clips]


async def compare(clips: list[bytes], args) -> dict[str, list[str]]:
    results = {"Apple": await apple(clips)}
    if args.nano:
        results["Nano"] = await nano(clips, Path(args.nano).expanduser())
    if args.cloud:
        from jarvis.vault import inject_env
        inject_env()
        if key := os.environ.get("DEEPGRAM_API_KEY"):
            try:
                results["Deepgram"] = await deepgram(clips, key)
            except Exception as exc:  # noqa: BLE001 - keep the on-device results
                print(f"Deepgram failed ({type(exc).__name__}); showing the others.")
        else:
            print("Deepgram skipped: no key found.")
    return results


def report(results: dict[str, list[str]]) -> None:
    print("\n" + "=" * 72)
    for index, sentence in enumerate(SENTENCES):
        print(f"\nYou read:  {sentence}")
        for name, heard in results.items():
            mistakes, _ = score(sentence, heard[index])
            print(f"  {name:9} {'exact' if not mistakes else f'{mistakes} wrong: {heard[index]}'}")
    print("\n" + "=" * 72)
    for name, heard in results.items():
        pairs = [score(said, text) for said, text in zip(SENTENCES, heard)]
        wrong, total = sum(p[0] for p in pairs), sum(p[1] for p in pairs)
        print(f"{name:9} {wrong:3} mistakes in {total} words; "
              f"{sum(not p[0] for p in pairs)} of {len(pairs)} sentences exact")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--cloud", action="store_true", help="also send the recording to Deepgram")
    parser.add_argument("--nano", metavar="FOLDER", help="installed Cohere Nano folder")
    parser.add_argument("--clips", metavar="FOLDER", help="use 1.wav, 2.wav, ... instead of the microphone")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="mortimer-hearing-") as folder:
        if args.clips:
            clips = []
            for number in range(1, len(SENTENCES) + 1):
                with wave.open(str(Path(args.clips) / f"{number}.wav")) as clip:
                    clips.append(clip.readframes(clip.getnframes()))
        else:
            clips = record(Path(folder))
        print("\nListening back...")
        results = asyncio.run(compare(clips, args))
    report(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
