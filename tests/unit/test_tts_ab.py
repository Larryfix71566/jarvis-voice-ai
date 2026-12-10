"""WS-44, closure plan 10.9 package 4: scripts/tts_ab.py, the blind listening
test. No audio hardware and no real speech service: folder sources are tiny
WAV files built in the test, and the service is an http.server on a loopback
port the OS picks. (tests/unit/test_local_tts_client.py fakes the service with
aiohttp inside the event loop; the script calls it with blocking urllib, so
that helper cannot serve it.)"""
from __future__ import annotations

import csv
import errno
import hashlib
import importlib.util
import json
import os
import re
import signal
import stat
import struct
import subprocess
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "tts_ab", Path(__file__).resolve().parents[2] / "scripts" / "tts_ab.py")
ab = importlib.util.module_from_spec(SPEC)
sys.modules["tts_ab"] = ab
SPEC.loader.exec_module(ab)

FILE_NAME = re.compile(r"a\d+\.wav")
SENTENCES = ["First line.", "Second line, a little longer.", "Third."]
PCM_GUID_TAIL = bytes.fromhex("000000001000800000aa00389b71")


# ---------------------------------------------------------------- helpers

def write_wav(path: Path, marker: int, rate: int = 16000, frames: int = 40) -> bytes:
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(bytes([marker, 0]) * frames)
    return path.read_bytes()


def make_folder(base: Path, name: str, marker: int, count: int = 3, rate: int = 16000) -> Path:
    folder = base / name
    folder.mkdir()
    for i in range(1, count + 1):
        write_wav(folder / f"{i:02d}.wav", marker + i, rate=rate)
    return folder


def chunk(tag: bytes, body: bytes) -> bytes:
    return tag + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) % 2 else b"")


def riff(chunks, magic: bytes = b"RIFF", form: bytes = b"WAVE") -> bytes:
    body = form + b"".join(chunk(tag, data) for tag, data in chunks)
    return magic + struct.pack("<I", len(body)) + body


def fmt_pcm(channels: int = 1, rate: int = 16000, bits: int = 16, tag: int = 1) -> bytes:
    align = channels * bits // 8
    return struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits)


def fmt_extensible(sub: int = 1, channels: int = 2, rate: int = 48000, bits: int = 24,
                   valid: int | None = None, mask: int = 0x3) -> bytes:
    align = channels * bits // 8
    return (struct.pack("<HHIIHH", 0xFFFE, channels, rate, rate * align, align, bits)
            + struct.pack("<HHI", 22, bits if valid is None else valid, mask)
            + struct.pack("<H", sub) + PCM_GUID_TAIL)


def info_list(**fields: bytes) -> bytes:
    return b"INFO" + b"".join(chunk(tag.encode(), value + b"\x00") for tag, value in fields.items())


def data_of(wav: bytes) -> bytes:
    """The bytes of the data chunk of a canonical RIFF/fmt/data file."""
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE" and wav[12:16] == b"fmt "
    fmt_len = struct.unpack("<I", wav[16:20])[0]
    at = 20 + fmt_len + (fmt_len % 2)
    assert wav[at:at + 4] == b"data"
    size = struct.unpack("<I", wav[at + 4:at + 8])[0]
    return wav[at + 8:at + 8 + size]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sentences_file(base: Path) -> Path:
    path = base / "sentences.txt"
    path.write_text("# the test sentences\n\n" + "\n".join(SENTENCES) + "\n\n", encoding="utf-8")
    return path


def folder_run(tmp_path: Path, out: Path, seed: int, extra: list[str] | None = None) -> int:
    """Two folder sources, alpha and bravo, three sentences."""
    for name, marker in (("alpha", 10), ("bravo", 50)):
        if not (tmp_path / name).exists():
            make_folder(tmp_path, name, marker)
    sentences = tmp_path / "sentences.txt"
    if not sentences.exists():
        sentences_file(tmp_path)
    return ab.main([
        "--out", str(out), "--seed", str(seed), "--sentences", str(sentences),
        "--source", f"alpha=folder:{tmp_path / 'alpha'}",
        "--source", f"bravo=folder:{tmp_path / 'bravo'}",
    ] + (extra or []))


def read_key(out: Path) -> dict:
    return json.loads((out / "key.json").read_text(encoding="utf-8"))


def mapping(out: Path) -> dict:
    return {f: (r["sentence"], r["source"]) for f, r in read_key(out)["files"].items()}


def snapshot(folder: Path) -> dict:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def no_staging_left(parent: Path) -> bool:
    return not [p.name for p in parent.iterdir() if p.name.startswith(".tts_ab")]


LOADING = {"ok": False, "error": "voice 'x' is not ready (loading); it is loading, try again",
           "state": "loading"}


class FakeSpeech:
    """Stands in for services/mortimer-speech: POST /synthesize and POST /warm."""

    def __init__(self):
        self.synth: list[dict] = []      # bodies of /synthesize requests, in order
        self.warm: list[dict] = []       # bodies of /warm requests
        self.other: list[str] = []       # anything else that arrived ("GET /x")
        self.types: list[str] = []
        self.fail_on_call: int | None = None   # 1-based /synthesize call to fail
        self.fail_status = 503
        self.fail_body: dict = {"ok": False, "error": "synthesis failed: boom"}
        self.loading_calls = 0           # the first N /synthesize calls answer 503 loading
        self.loading_always = False
        self.warm_status = 200
        self.empty_on_call: int | None = None
        self.rate_header = "24000"
        self.content_type: str | None = "application/octet-stream"
        self.body_override: bytes | None = None
        self.redirect_to: str | None = None
        self.truncate: str | None = None       # "length" or "chunked"
        self.stall = threading.Event()
        self.stall_s = 0.0
        self.trickle: tuple | None = None      # (bytes per piece, seconds between, pieces)
        self.on_synth = None                   # called with the 1-based call number
        self.health: dict = {"ok": True, "engine": "fake", "sample_rate": 24000}
        self.health_calls = 0
        self.raw_reply: bytes | None = None    # sent as the whole answer to /synthesize
        # Designed voices as the real service runs them (mortimer_speech.py warm()/stream()):
        # a request for a voice that is cold or failed starts its load again and reads
        # `loading`; here every load fails after load_fail_after seconds.
        self.designed: dict[str, str] = {}
        self.load_fail_after = 0.05
        self.load_reason = "failed: weights missing"
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # keep pytest output quiet
                pass

            def reply(self, status, data, content_type, extra=None):
                self.send_response(status)
                if content_type:
                    self.send_header("Content-Type", content_type)
                for name, value in (extra or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

            def reply_json(self, status, body):
                self.reply(status, json.dumps(body).encode(), "application/json")

            def start_load(self, voice):
                state = fake.designed[voice]
                if state == "cold" or state.startswith("failed"):
                    fake.designed[voice] = "loading"
                    timer = threading.Timer(fake.load_fail_after, fake.designed.__setitem__,
                                            (voice, fake.load_reason))
                    timer.daemon = True
                    timer.start()

            def do_GET(self):
                if self.path == "/health":
                    fake.health_calls += 1
                    health = dict(fake.health)
                    if fake.designed:
                        health["designed"] = dict(fake.designed)
                    self.reply_json(200, health)
                    return
                fake.other.append("GET " + self.path)
                self.reply(200, b"\x01\x00" * 30, "application/octet-stream")

            def do_POST(self):
                try:
                    self.handle_post()
                except OSError:
                    pass  # the client gave up (a timeout test)

            def handle_post(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/warm":
                    fake.warm.append(body)
                    if body.get("voice") in fake.designed:
                        self.start_load(body["voice"])
                    self.reply_json(fake.warm_status, {"ok": True, "voice": body.get("voice"),
                                                       "state": "loading"})
                    return
                if self.path != "/synthesize":
                    fake.other.append("POST " + self.path)
                    self.reply_json(404, {"ok": False})
                    return
                fake.synth.append(body)
                fake.types.append(self.headers.get("Content-Type"))
                call = len(fake.synth)
                if fake.on_synth is not None:
                    fake.on_synth(call)
                if fake.stall_s:
                    fake.stall.wait(fake.stall_s)
                if fake.raw_reply is not None:
                    self.wfile.write(fake.raw_reply)
                    self.close_connection = True
                    return
                if fake.redirect_to:
                    self.reply(302, b"", None, {"Location": fake.redirect_to + "/synthesize"})
                    return
                if body.get("voice") in fake.designed:
                    self.start_load(body["voice"])
                    self.reply_json(503, dict(LOADING, state="loading"))
                    return
                if fake.loading_always or call <= fake.loading_calls:
                    self.reply_json(503, LOADING)
                    return
                if call == fake.fail_on_call:
                    self.reply_json(fake.fail_status, fake.fail_body)
                    return
                pcm = fake.pcm_for(body["voice"], body["text"])
                if call == fake.empty_on_call:
                    pcm = b""
                if fake.body_override is not None:
                    pcm = fake.body_override
                headers = {"X-Sample-Rate": fake.rate_header}
                if fake.truncate == "length":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("X-Sample-Rate", fake.rate_header)
                    self.send_header("Content-Length", str(len(pcm) + 100))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(pcm)
                    self.close_connection = True
                    return
                if fake.truncate == "chunked" or fake.trickle:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("X-Sample-Rate", fake.rate_header)
                    self.send_header("Transfer-Encoding", "chunked")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    if fake.trickle:
                        size, gap, pieces = fake.trickle
                        for _ in range(pieces):
                            self.wfile.write(b"%x\r\n" % size + b"\x01" * size + b"\r\n")
                            self.wfile.flush()
                            if fake.stall.wait(gap):
                                return
                        self.wfile.write(b"0\r\n\r\n")
                        return
                    self.wfile.write(b"%x\r\n" % len(pcm) + pcm + b"\r\n")
                    return  # no terminating chunk: the stream was cut
                self.reply(200, pcm, fake.content_type, headers)

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @staticmethod
    def pcm_for(voice: str, text: str) -> bytes:
        return bytes([len(voice), 0]) * 30 + bytes([len(text) % 250, 0]) * 30

    def close(self):
        self.stall.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def fake():
    service = FakeSpeech()
    yield service
    service.close()


@pytest.fixture(autouse=True)
def quick_retries(monkeypatch):
    monkeypatch.setattr(ab, "WARM_POLL_S", 0.01, raising=False)


def service_run(tmp_path: Path, out: Path, url: str, seed: int = 4,
                extra: list[str] | None = None) -> int:
    """alpha and charlie from the service, bravo from a folder; three sentences."""
    if not (tmp_path / "bravo").exists():
        make_folder(tmp_path, "bravo", 50)
    if not (tmp_path / "sentences.txt").exists():
        sentences_file(tmp_path)
    return ab.main([
        "--out", str(out), "--seed", str(seed), "--sentences", str(tmp_path / "sentences.txt"),
        "--service-url", url, "--timeout", "5",
        "--source", "alpha=service:bm_test",
        "--source", f"bravo=folder:{tmp_path / 'bravo'}",
        "--source", "charlie=service:designed:demo",
    ] + (extra or []))


def hand_made_run(folder: Path, scores: dict[tuple[int, str], object] | None = None,
                  metrics: dict[str, str | None] | None = None) -> dict:
    """A finished run written by hand: three sources, four sentences."""
    names = ["alpha", "bravo", "charlie"]
    folder.mkdir(parents=True, exist_ok=True)
    files, number = {}, 0
    for sentence in range(1, 5):
        for name in names:
            number += 1
            files[f"a{number}.wav"] = {"sentence": sentence, "source": name}
    metrics = metrics or {}
    key = {
        "version": 1, "created_utc": "2026-12-07T00:00:00Z", "seed": 5,
        "sentences": ["one", "two", "three", "four"],
        "sources": [{"name": n, "kind": "folder", "path": f"/nowhere/{n}",
                     "metrics_json": metrics.get(n)} for n in names],
        "files": files,
    }
    (folder / "key.json").write_text(json.dumps(key), encoding="utf-8")
    if scores is not None:
        rows = ["file,score"]
        for file, record in files.items():
            pair = (record["sentence"], record["source"])
            if pair in scores:
                rows.append(f"{file},{scores[pair]}")
        (folder / "scores.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return key


# Hand-computed example. Rows are sentences; columns alpha, bravo, charlie.
#   1:  5 3 4   alpha wins outright
#   2:  4 4 2   alpha and bravo tie
#   3:  2 5 5   bravo and charlie tie
#   4:  3 3 3   all three tie
# Means: alpha 14/4 = 3.50, bravo 15/4 = 3.75, charlie 14/4 = 3.50.
# Pairs (first wins, second wins, ties):
#   alpha-bravo   1 1 2    alpha-charlie 2 1 1    bravo-charlie 1 1 2
EXAMPLE = {
    (1, "alpha"): 5, (1, "bravo"): 3, (1, "charlie"): 4,
    (2, "alpha"): 4, (2, "bravo"): 4, (2, "charlie"): 2,
    (3, "alpha"): 2, (3, "bravo"): 5, (3, "charlie"): 5,
    (4, "alpha"): 3, (4, "bravo"): 3, (4, "charlie"): 3,
}


# ---------------------------------------------------------------- the shuffle

def test_plan_is_deterministic_for_a_seed_and_differs_across_seeds():
    names = ["alpha", "bravo", "charlie"]
    first = ab.plan_run(8, names, 1234)
    assert first == ab.plan_run(8, names, 1234)
    assert first != ab.plan_run(8, names, 1235)
    files, listening = first
    assert list(files) == [f"a{i}.wav" for i in range(1, 25)]  # numbered across the whole run
    assert sorted(files.values()) == sorted((s, n) for s in range(1, 9) for n in names)
    assert [s for s, _ in listening] == list(range(1, 9))
    for sentence, group in listening:
        assert sorted(group) == sorted(f for f, (s, _) in files.items() if s == sentence)


def test_listening_order_within_a_sentence_is_shuffled():
    # Without its own shuffle each sentence's clips would always be listed in
    # rising file number. Over many seeds both orders must turn up about equally.
    rising = falling = 0
    for seed in range(300):
        _, listening = ab.plan_run(3, ["alpha", "bravo"], seed)
        for _, group in listening:
            numbers = [int(name[1:-4]) for name in group]
            if numbers == sorted(numbers):
                rising += 1
            else:
                falling += 1
    assert rising + falling == 900
    assert 300 < rising < 600 and 300 < falling < 600
    # And it is pinned by the seed.
    assert ab.plan_run(3, ["alpha", "bravo"], 7)[1] == ab.plan_run(3, ["alpha", "bravo"], 7)[1]


def test_generated_runs_repeat_for_a_seed_and_differ_across_seeds(tmp_path):
    assert folder_run(tmp_path, tmp_path / "run1", 7) == 0
    assert folder_run(tmp_path, tmp_path / "run2", 7) == 0
    assert folder_run(tmp_path, tmp_path / "run3", 8) == 0
    assert mapping(tmp_path / "run1") == mapping(tmp_path / "run2")
    assert (tmp_path / "run1" / "sheet.csv").read_bytes() == (tmp_path / "run2" / "sheet.csv").read_bytes()
    for file in mapping(tmp_path / "run1"):
        assert (tmp_path / "run1" / file).read_bytes() == (tmp_path / "run2" / file).read_bytes()
    assert mapping(tmp_path / "run1") != mapping(tmp_path / "run3")


def test_shuffle_never_uses_the_global_random_module(tmp_path, monkeypatch):
    import random

    def forbidden(*args, **kwargs):
        raise AssertionError("the global random module was used")

    for name in ("shuffle", "random", "randrange", "randint", "sample", "choice", "seed"):
        monkeypatch.setattr(random, name, forbidden)
    assert folder_run(tmp_path, tmp_path / "seeded", 3) == 0
    # No --seed at all: a fresh seed, still not from the global module.
    out = tmp_path / "fresh"
    assert ab.main(["--out", str(out), "--sentences", str(tmp_path / "sentences.txt"),
                    "--source", f"alpha=folder:{tmp_path / 'alpha'}",
                    "--source", f"bravo=folder:{tmp_path / 'bravo'}"]) == 0
    assert isinstance(read_key(out)["seed"], int)


def test_default_seed_is_fresh_and_recorded(tmp_path):
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    sentences_file(tmp_path)
    seeds = []
    for run in ("r1", "r2"):
        out = tmp_path / run
        assert ab.main(["--out", str(out), "--sentences", str(tmp_path / "sentences.txt"),
                        "--source", f"alpha=folder:{tmp_path / 'alpha'}",
                        "--source", f"bravo=folder:{tmp_path / 'bravo'}"]) == 0
        key = read_key(out)
        seeds.append(key["seed"])
        # The recorded seed reproduces the run's names.
        files, _ = ab.plan_run(3, ["alpha", "bravo"], key["seed"])
        assert {f: tuple(p) for f, p in files.items()} == mapping(out)
    assert seeds[0] != seeds[1]


def test_file_names_carry_no_information(tmp_path):
    assert folder_run(tmp_path, tmp_path / "run1", 21) == 0
    assert folder_run(tmp_path, tmp_path / "run2", 22) == 0
    name_of_1 = {pair: f for f, pair in mapping(tmp_path / "run1").items()}
    name_of_2 = {pair: f for f, pair in mapping(tmp_path / "run2").items()}
    assert name_of_1.keys() == name_of_2.keys()
    assert any(name_of_1[pair] != name_of_2[pair] for pair in name_of_1)
    # Across many seeds a given (sentence, source) lands on every name, and a
    # given name holds every source and every sentence.
    names_of_pair, sources_of_a1, sentences_of_a1 = set(), set(), set()
    for seed in range(200):
        files, _ = ab.plan_run(3, ["alpha", "bravo"], seed)
        names_of_pair.update(f for f, pair in files.items() if pair == (1, "alpha"))
        sentences_of_a1.add(files["a1.wav"][0])
        sources_of_a1.add(files["a1.wav"][1])
    assert names_of_pair == {f"a{i}.wav" for i in range(1, 7)}
    assert sources_of_a1 == {"alpha", "bravo"}
    assert sentences_of_a1 == {1, 2, 3}


# ---------------------------------------------------------------- what a run writes

def test_key_is_complete_and_matches_the_files_on_disk(tmp_path):
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 11) == 0
    key = read_key(out)
    assert key["seed"] == 11
    assert key["sentences"] == SENTENCES
    assert [s["name"] for s in key["sources"]] == ["alpha", "bravo"]
    on_disk = sorted(p.name for p in out.iterdir())
    assert on_disk == sorted(list(key["files"]) + ["key.json", "sheet.csv", "README.txt"])
    assert sorted(key["files"]) == sorted(f"a{i}.wav" for i in range(1, 7))
    assert sorted(mapping(out).values()) == sorted(
        (s, n) for s in (1, 2, 3) for n in ("alpha", "bravo"))
    # Each clip holds the right source's samples for that sentence, and the key
    # records the hash of the original file and of its audio.
    for file, record in key["files"].items():
        original = (tmp_path / record["source"] / f"{record['sentence']:02d}.wav").read_bytes()
        assert record["original_file"] == f"{record['sentence']:02d}.wav"
        assert data_of((out / file).read_bytes()) == data_of(original)
        assert record["original_sha256"] == sha(original)
        assert record["audio_sha256"] == sha(data_of(original))


def test_folder_clips_keep_their_own_format(tmp_path):
    make_folder(tmp_path, "alpha", 10, rate=44100)
    make_folder(tmp_path, "bravo", 50, rate=8000)
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 2) == 0
    rates = set()
    for file, (sentence, source) in mapping(out).items():
        with wave.open(str(out / file), "rb") as reader:
            rates.add((source, reader.getframerate()))
    assert rates == {("alpha", 44100), ("bravo", 8000)}


def test_sheet_lists_every_file_by_sentence_without_the_mapping(tmp_path):
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 11) == 0
    with open(out / "sheet.csv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert list(rows[0]) == ["sentence", "text", "file", "score"]
    assert [int(r["sentence"]) for r in rows] == [1, 1, 2, 2, 3, 3]
    assert all(r["score"] == "" for r in rows)
    key = read_key(out)
    assert sorted(r["file"] for r in rows) == sorted(key["files"])
    for row in rows:
        assert key["files"][row["file"]]["sentence"] == int(row["sentence"])
        assert row["text"] == SENTENCES[int(row["sentence"]) - 1]
    for name in ("sheet.csv", "README.txt"):
        text = (out / name).read_text(encoding="utf-8")
        assert "alpha" not in text and "bravo" not in text
    readme = " ".join((out / "README.txt").read_text(encoding="utf-8").split())
    assert "file,score" in readme and "key.json" in readme
    # F2: the README says exactly what was and was not done to folder clips.
    assert "samples are bit for bit those of the file supplied" in readme
    assert "title, artist, encoder" in readme and "were left out" in readme
    assert "Sample rate, bit depth, number of channels and loudness" in readme
    assert "byte-for-byte" not in readme


def test_generation_prints_counts_and_the_folder_only(tmp_path, capsys):
    out = tmp_path / "blind"
    assert folder_run(tmp_path, out, 987654321) == 0
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert str(out) in captured.out
    assert "Clips: 6" in captured.out
    assert not FILE_NAME.search(text)           # no clip is named at all
    assert "987654321" not in text              # nor the seed
    assert ".tts_ab" not in text                # nor the private staging folder
    for line in text.splitlines():              # a source name appears only inside a path
        cleaned = line.replace(str(tmp_path), "")
        assert "alpha" not in cleaned and "bravo" not in cleaned


def test_sentences_file_skips_blank_lines_and_comments(tmp_path):
    path = tmp_path / "s.txt"
    path.write_text("\n# comment\nOne.\n\n   # indented comment\n  Two.  \n", encoding="utf-8")
    assert ab.load_sentences(str(path)) == (["One.", "Two."], 2)
    built_in, skipped = ab.load_sentences(None)
    assert len(built_in) == 8 and len(set(built_in)) == 8 and skipped == 0


def test_skipped_comment_lines_are_counted_in_the_summary(tmp_path, capsys):
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    path = tmp_path / "sentences.txt"
    path.write_text("# header\nOne.\n#1 on the list is two.\nTwo.\nThree.\n", encoding="utf-8")
    assert folder_run(tmp_path, tmp_path / "run", 1) == 0
    out = capsys.readouterr().out
    assert "Sentences: 3" in out
    assert "2 lines starting with # were skipped" in out
    capsys.readouterr()
    path.write_text("One.\nTwo.\nThree.\n", encoding="utf-8")
    assert folder_run(tmp_path, tmp_path / "run2", 1) == 0
    assert "starting with #" not in capsys.readouterr().out


def test_sentences_file_that_is_not_utf8_refuses(tmp_path, capsys):
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    (tmp_path / "sentences.txt").write_bytes("Caf\xe9 one.\nTwo.\nThree.\n".encode("latin-1"))
    assert folder_run(tmp_path, tmp_path / "run", 1) == 2
    assert "UTF-8" in capsys.readouterr().err
    assert not (tmp_path / "run").exists()


def test_folder_files_are_matched_in_number_order(tmp_path):
    folder = tmp_path / "many"
    folder.mkdir()
    for i in range(1, 12):
        write_wav(folder / f"clip{i}.wav", i)  # clip10 must follow clip9, not clip1
    (folder / "._clip1.wav").write_bytes(b"not audio")  # a macOS sidecar file is skipped
    (folder / "notes.txt").write_text("ignored", encoding="utf-8")
    clips, metrics = ab.read_folder_source(ab.Source("many", "folder", str(folder)), 11)
    assert [clip.name for clip in clips] == [f"clip{i}.wav" for i in range(1, 12)]
    assert metrics is None


def test_natural_key_orders_any_mix_of_names():
    names = ["clip1.wav2.wav", "clip1.wav", "clip10.wav", "clip2.wav", "2.wav", "10.wav", "b.wav",
             "1²2.wav", "CLIP3.wav", "clip.wav", "٣.wav"]
    ordered = sorted(names, key=ab.natural_key)  # must not raise
    assert sorted(reversed(names), key=ab.natural_key) == ordered
    assert ordered.index("2.wav") < ordered.index("10.wav")
    assert ordered.index("clip1.wav") < ordered.index("clip1.wav2.wav")
    assert ordered.index("clip2.wav") < ordered.index("CLIP3.wav") < ordered.index("clip10.wav")


# ---------------------------------------------------------------- F1: --out is never damaged

def test_out_added_to_during_synthesis_survives_a_failed_run(tmp_path, fake):
    """(a) A file put into a pre-existing empty --out while the run is
    synthesizing is still there after the service fails."""
    out = tmp_path / "run"
    out.mkdir()

    def add_file(call):
        if call == 2:
            (out / "mine.txt").write_text("keep me", encoding="utf-8")

    fake.on_synth = add_file
    fake.fail_on_call = 3
    fake.fail_status = 500
    assert service_run(tmp_path, out, fake.url) == 1
    assert snapshot(out) == {"mine.txt": b"keep me"}
    assert no_staging_left(tmp_path)


def test_out_added_to_during_synthesis_refuses_at_publish(tmp_path, fake, capsys):
    out = tmp_path / "run"
    out.mkdir()
    fake.on_synth = lambda call: (out / "mine.txt").write_text("keep me", encoding="utf-8")
    assert service_run(tmp_path, out, fake.url) == 2
    assert "changed during the run" in capsys.readouterr().err
    assert snapshot(out) == {"mine.txt": b"keep me"}
    assert no_staging_left(tmp_path)


def test_a_failed_second_run_does_not_delete_a_finished_first_run(tmp_path, fake):
    """(b) Run A finishes into --out while run B is still synthesizing; B then
    fails. A's finished run, key.json included, is untouched."""
    out = tmp_path / "run"
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    sentences_file(tmp_path)
    results = {}

    def run_a(call):
        if call == 1:
            results["a"] = folder_run(tmp_path, out, 5)
            results["snapshot"] = snapshot(out)

    fake.on_synth = run_a
    fake.fail_on_call = 4
    fake.fail_status = 500
    assert service_run(tmp_path, out, fake.url) == 1
    assert results["a"] == 0
    assert "key.json" in results["snapshot"]
    assert snapshot(out) == results["snapshot"]
    assert no_staging_left(tmp_path)


def test_a_second_run_never_overwrites_a_run_published_meanwhile(tmp_path, fake, capsys):
    """(c) Both runs succeed in collecting their audio; the one that publishes
    second refuses and leaves the first exactly as it was."""
    out = tmp_path / "run"
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    sentences_file(tmp_path)
    results = {}

    def run_a(call):
        if call == 1:
            results["a"] = folder_run(tmp_path, out, 5)
            results["snapshot"] = snapshot(out)

    fake.on_synth = run_a
    assert service_run(tmp_path, out, fake.url) == 2
    err = capsys.readouterr().err
    assert "changed during the run" in err
    assert ".tts_ab" not in err
    assert results["a"] == 0
    assert snapshot(out) == results["snapshot"]
    assert read_key(out)["seed"] == 5
    assert no_staging_left(tmp_path)


def test_ctrl_c_during_synthesis_leaves_an_empty_out_in_place(tmp_path, fake, monkeypatch):
    """(d) An interrupt removes nothing the run did not create."""
    out = tmp_path / "run"
    out.mkdir()

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(ab, "synthesize", interrupted)
    try:
        code = service_run(tmp_path, out, fake.url)
    except KeyboardInterrupt:
        code = "raised"
    assert out.is_dir() and not any(out.iterdir())
    assert code == 130
    assert no_staging_left(tmp_path)


def test_ctrl_c_while_writing_removes_only_the_staging_folder(tmp_path, monkeypatch):
    out = tmp_path / "run"
    out.mkdir()

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(ab, "readme_text", interrupted)  # clips and the sheet are written by then
    try:
        code = folder_run(tmp_path, out, 1)
    except KeyboardInterrupt:
        code = "raised"
    assert code == 130
    assert out.is_dir() and not any(out.iterdir())
    assert no_staging_left(tmp_path)


def test_symlinked_out_is_refused(tmp_path, capsys):
    """(e) A symlink is refused before anything is read or written."""
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)
    assert folder_run(tmp_path, link, 1) == 2
    assert "symbolic link" in capsys.readouterr().err
    assert link.is_symlink() and not any(target.iterdir())
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "nowhere")
    assert folder_run(tmp_path, dangling, 1) == 2
    assert "symbolic link" in capsys.readouterr().err
    assert dangling.is_symlink() and not (tmp_path / "nowhere").exists()
    assert no_staging_left(tmp_path)


def test_a_write_failure_leaves_no_partial_clips(tmp_path, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(ab, "readme_text", broken)  # clips and the sheet are written by then
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1) == 1
    assert "disk full" in capsys.readouterr().err
    assert not out.exists()
    assert no_staging_left(tmp_path)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert folder_run(tmp_path, empty, 1) == 1
    assert empty.is_dir() and not any(empty.iterdir())
    assert no_staging_left(tmp_path)


def test_staging_folder_is_private_removed_and_never_printed(tmp_path, monkeypatch, capsys):
    made = []
    real = ab.tempfile.mkdtemp

    def spy(*args, **kwargs):
        path = real(*args, **kwargs)
        made.append(Path(path))
        return path

    monkeypatch.setattr(ab.tempfile, "mkdtemp", spy)
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1) == 0
    assert len(made) == 2                  # the up-front probe, then the run's staging folder
    for folder in made:
        assert folder.parent == tmp_path and folder.name.startswith(".tts_ab-")
        assert not folder.exists()         # the probe was removed; the staging folder became --out
    assert no_staging_left(tmp_path)
    text = "".join(capsys.readouterr())
    assert all(folder.name not in text for folder in made) and ".tts_ab" not in text
    # The published folder has ordinary permissions, not the staging folder's 0700.
    umask = os.umask(0)
    os.umask(umask)
    assert stat.S_IMODE(out.stat().st_mode) == 0o777 & ~umask
    # A failure removes the staging folder too.
    made.clear()
    monkeypatch.setattr(ab, "readme_text", lambda *a, **k: (_ for _ in ()).throw(OSError("no")))
    assert folder_run(tmp_path, tmp_path / "run2", 1) == 1
    assert len(made) == 2 and not any(folder.exists() for folder in made)


def test_rename_that_fails_because_out_reappeared_refuses(tmp_path, monkeypatch, capsys):
    def refuse(src, dst):
        raise OSError(errno.ENOTEMPTY, "Directory not empty")

    monkeypatch.setattr(ab.os, "rename", refuse)
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1) == 2
    assert "changed during the run" in capsys.readouterr().err
    assert not out.exists()
    assert no_staging_left(tmp_path)


def test_out_whose_parent_is_missing_is_refused(tmp_path, capsys):
    out = tmp_path / "missing" / "run"
    assert folder_run(tmp_path, out, 1) == 2
    assert "does not exist" in capsys.readouterr().err
    assert not (tmp_path / "missing").exists()


def test_non_empty_out_refuses_and_is_left_alone(tmp_path, capsys):
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1) == 0
    before = snapshot(out)
    assert folder_run(tmp_path, out, 2) != 0
    assert "never overwritten" in capsys.readouterr().err
    assert snapshot(out) == before
    # A file in the way refuses too; an empty folder is accepted.
    blocker = tmp_path / "a_file"
    blocker.write_text("x", encoding="utf-8")
    assert folder_run(tmp_path, blocker, 2) != 0
    assert blocker.read_text(encoding="utf-8") == "x"
    empty = tmp_path / "empty"
    empty.mkdir()
    empty.chmod(0o750)
    assert folder_run(tmp_path, empty, 2) == 0
    assert (empty / "key.json").is_file()
    assert stat.S_IMODE(empty.stat().st_mode) == 0o750  # the user's folder keeps its permissions
    assert no_staging_left(tmp_path)


# ---------------------------------------------------------------- F2 / F5: folder WAVs

SECRET = b"PocketSecretVoice"
ENCODER = b"QwenEncoder 9.1"
SAMPLES = bytes(range(1, 81))


def tagged_folder(base: Path, name: str, wavs: list[bytes]) -> Path:
    folder = base / name
    folder.mkdir()
    for i, raw in enumerate(wavs, start=1):
        (folder / f"{i:02d}.wav").write_bytes(raw)
    return folder


def run_with(tmp_path: Path, alpha_wavs: list[bytes], out: Path) -> int:
    tagged_folder(tmp_path, "alpha", alpha_wavs)
    return folder_run(tmp_path, out, 3)


def test_folder_clip_keeps_its_samples_and_loses_its_tags(tmp_path):
    tags = info_list(INAM=b"Voice by " + SECRET, IART=SECRET, ISFT=ENCODER)
    before = riff([(b"LIST", tags), (b"bext", SECRET * 3), (b"JUNK", b"\x00" * 7),
                   (b"fmt ", fmt_pcm()), (b"id3 ", b"ID3\x03" + ENCODER), (b"data", SAMPLES)])
    after = riff([(b"fmt ", fmt_pcm()), (b"data", SAMPLES + b"\x55\x66"), (b"LIST", tags),
                  (b"iXML", b"<x>" + SECRET + b"</x>"), (b"cue ", b"\x00" * 4)])
    plain = riff([(b"fmt ", fmt_pcm()), (b"fact", struct.pack("<I", 40)), (b"PEAK", ENCODER),
                  (b"data", SAMPLES)])
    originals = [before, after, plain]
    out = tmp_path / "run"
    assert run_with(tmp_path, originals, out) == 0
    key = read_key(out)
    seen = 0
    for file, record in key["files"].items():
        written = (out / file).read_bytes()
        for needle in (SECRET, ENCODER, b"LIST", b"INFO", b"bext", b"JUNK", b"id3 ", b"iXML",
                       b"cue ", b"fact", b"PEAK"):
            assert needle not in written
        if record["source"] != "alpha":
            continue
        seen += 1
        original = originals[record["sentence"] - 1]
        samples = SAMPLES + b"\x55\x66" if record["sentence"] == 2 else SAMPLES
        # Only RIFF/WAVE, fmt and data, with the right sizes; fmt and data verbatim.
        assert written == riff([(b"fmt ", fmt_pcm()), (b"data", samples)])
        assert record["original_sha256"] == sha(original)
        assert record["audio_sha256"] == sha(samples)
    assert seen == 3
    for name in ("sheet.csv", "README.txt"):
        assert SECRET not in (out / name).read_bytes()


def test_odd_length_chunks_are_padded_on_the_way_in_and_out(tmp_path):
    odd = bytes(range(1, 42))  # 41 bytes of 8-bit mono audio
    originals = [
        # an odd-length tag chunk before the audio: its pad byte must be skipped
        riff([(b"LIST", info_list(INAM=SECRET + b"x")[:-1]), (b"fmt ", fmt_pcm(bits=8)),
              (b"data", odd)]),
        # an odd-length data chunk followed by a tag chunk
        riff([(b"fmt ", fmt_pcm(bits=8)), (b"data", odd), (b"LIST", info_list(IART=SECRET))]),
        # an odd-length data chunk at the very end with its pad byte missing
        riff([(b"fmt ", fmt_pcm(bits=8)), (b"data", odd)])[:-1],
    ]
    out = tmp_path / "run"
    assert run_with(tmp_path, originals, out) == 0
    for file, record in read_key(out)["files"].items():
        if record["source"] != "alpha":
            continue
        written = (out / file).read_bytes()
        assert written == riff([(b"fmt ", fmt_pcm(bits=8)), (b"data", odd)])
        assert len(written) % 2 == 0 and written.endswith(odd + b"\x00")
        assert struct.unpack("<I", written[4:8])[0] == len(written) - 8
        assert record["audio_sha256"] == sha(odd)
        with wave.open(str(out / file), "rb") as reader:
            assert (reader.getsampwidth(), reader.getnframes()) == (1, 41)
            assert reader.readframes(41) == odd


def test_extensible_pcm_is_accepted_and_its_fmt_chunk_kept(tmp_path):
    audio = bytes(range(60)) * 2  # 20 frames of 24-bit stereo
    original = riff([(b"fmt ", fmt_extensible()), (b"fact", b"\x14\x00\x00\x00"), (b"data", audio)])
    out = tmp_path / "run"
    assert run_with(tmp_path, [original] * 3, out) == 0
    for file, record in read_key(out)["files"].items():
        if record["source"] == "alpha":
            assert (out / file).read_bytes() == riff([(b"fmt ", fmt_extensible()), (b"data", audio)])
    clip = ab.parse_wav(original)
    assert (clip.channels, clip.rate, clip.bits, clip.frames) == (2, 48000, 24, 20)


FLOAT32 = riff([(b"fmt ", fmt_pcm(bits=32, tag=3) + b"\x00\x00"), (b"fact", b"\x0a\x00\x00\x00"),
                (b"data", b"\x00" * 40)])
GOOD = riff([(b"fmt ", fmt_pcm()), (b"data", SAMPLES)])


@pytest.mark.parametrize("bad, words", [
    (FLOAT32, ["floating-point", "16- or 24-bit PCM"]),
    (riff([(b"fmt ", fmt_extensible(sub=3, bits=32)), (b"data", b"\x00" * 64)]),
     ["floating-point", "16- or 24-bit PCM"]),
    (riff([(b"fmt ", fmt_pcm(tag=0x55)), (b"data", b"\x00" * 40)]),
     ["compressed", "0x0055", "16- or 24-bit PCM"]),
    (riff([(b"fmt ", fmt_pcm(bits=8, tag=6)), (b"data", b"\x00" * 40)]),
     ["compressed", "16- or 24-bit PCM"]),
    (riff([(b"fmt ", fmt_extensible(sub=0x55)), (b"data", b"\x00" * 60)]),
     ["compressed", "16- or 24-bit PCM"]),
    (riff([(b"ds64", b"\x00" * 28), (b"fmt ", fmt_pcm()), (b"data", SAMPLES)], magic=b"RF64"),
     ["RF64", "16- or 24-bit PCM"]),
    (riff([(b"fmt ", fmt_pcm()), (b"data", SAMPLES)], magic=b"RIFX"), ["RIFX", "16- or 24-bit PCM"]),
    (GOOD[:-30], ["data", "truncated"]),
    (GOOD[:40] + struct.pack("<I", 0xFFFFFFFF) + GOOD[44:], ["data", "truncated"]),
    (riff([(b"fmt ", fmt_pcm()), (b"data", b"")]), ["no audio"]),
    (riff([(b"fmt ", fmt_pcm(channels=2)), (b"data", b"\x01\x02")]), ["no audio"]),
    (riff([(b"fmt ", fmt_pcm())]), ["no data chunk"]),
    (riff([(b"data", SAMPLES)]), ["no fmt chunk"]),
    (riff([(b"fmt ", fmt_pcm()), (b"data", SAMPLES), (b"data", SAMPLES)]), ["more than one data"]),
    (riff([(b"fmt ", fmt_pcm()), (b"data", SAMPLES)], form=b"AVI "), ["not a WAV file"]),
    (b"this is not a wav file at all", ["not a WAV file"]),
    (b"", ["not a WAV file"]),
    (riff([(b"fmt ", fmt_pcm()[:14]), (b"data", SAMPLES)]), ["fmt chunk"]),
    (riff([(b"fmt ", struct.pack("<HHIIHH", 1, 1, 16000, 32000, 3, 16)), (b"data", SAMPLES)]),
     ["header"]),
], ids=["float", "extensible-float", "mp3", "alaw", "extensible-compressed", "rf64", "rifx",
        "truncated", "data-size-too-big", "empty-data", "less-than-one-frame", "no-data",
        "no-fmt", "two-data", "not-wave", "not-riff", "empty-file", "short-fmt", "bad-align"])
def test_folder_wav_that_cannot_be_used_is_refused_before_the_run(tmp_path, fake, capsys, bad, words):
    tagged_folder(tmp_path, "bravo", [GOOD, bad, GOOD])
    sentences_file(tmp_path)
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 2
    err = capsys.readouterr().err
    assert "'bravo'" in err and "02.wav" in err
    for word in words:
        assert word in err
    assert not out.exists()
    assert fake.synth == [] and fake.warm == []  # refused before the service was asked for anything
    assert no_staging_left(tmp_path)


def test_wav_acceptance_does_not_go_through_the_wave_module(tmp_path, monkeypatch):
    """F5: what is accepted cannot depend on what this Python's `wave` reads."""
    def forbidden(*args, **kwargs):
        raise AssertionError("wave.open was used to read a folder clip")

    folder = tagged_folder(tmp_path, "alpha", [GOOD, riff([(b"fmt ", fmt_extensible()),
                                                          (b"data", b"\x00" * 60)])])
    tagged_folder(tmp_path, "bravo", [FLOAT32])
    monkeypatch.setattr(wave, "open", forbidden)
    clips, _ = ab.read_folder_source(ab.Source("alpha", "folder", str(folder)), 2)
    assert [clip.name for clip in clips] == ["01.wav", "02.wav"]
    with pytest.raises(ab.Refusal, match="floating-point"):
        ab.read_folder_source(ab.Source("bravo", "folder", str(tmp_path / "bravo")), 1)


def test_reveal_checks_folder_clips_against_the_recorded_audio_hashes(tmp_path, capsys):
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 17) == 0
    key = read_key(out)
    (out / "scores.csv").write_text(
        "file,score\n" + "".join(f"{f},3\n" for f in key["files"]), encoding="utf-8")
    capsys.readouterr()
    assert ab.main(["--reveal", str(out)]) == 0
    assert "6 of 6 clips still hold the audio recorded in key.json" in capsys.readouterr().out
    victim = out / "a2.wav"
    raw = bytearray(victim.read_bytes())
    raw[-1] ^= 0xFF
    victim.write_bytes(bytes(raw))
    (out / "a5.wav").rename(out / "elsewhere.wav")
    assert ab.main(["--reveal", str(out)]) == 1  # the results are printed, then the exit says so
    printed = capsys.readouterr().out
    assert "Mean score by source" in printed
    assert "4 of 6 clips still hold the audio recorded in key.json" in printed
    assert "a2.wav: the audio differs" in printed and "a5.wav: not in the folder" in printed


# ---------------------------------------------------------------- refusals before a run

def test_folder_count_mismatch_refuses_and_names_both_counts(tmp_path, capsys):
    make_folder(tmp_path, "alpha", 10, count=3)
    make_folder(tmp_path, "bravo", 50, count=2)
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1) != 0
    err = capsys.readouterr().err
    assert "bravo" in err and "2 WAV files" in err and "3 sentences" in err
    assert not out.exists()


def test_one_source_refuses_two_is_enough(tmp_path, capsys):
    make_folder(tmp_path, "alpha", 10)
    sentences = sentences_file(tmp_path)
    out = tmp_path / "run"
    assert ab.main(["--out", str(out), "--sentences", str(sentences),
                    "--source", f"alpha=folder:{tmp_path / 'alpha'}"]) != 0
    assert "two or more" in capsys.readouterr().err
    assert ab.main(["--out", str(out), "--sentences", str(sentences)]) != 0
    assert not out.exists()
    assert folder_run(tmp_path, out, 1) == 0


@pytest.mark.parametrize("spec", [
    "alpha", "alpha=folder", "alpha=folder:", "=folder:/x", "alpha=cloud:x", "al pha=folder:/x"])
def test_bad_source_spec_refuses(spec):
    with pytest.raises(ab.Refusal):
        ab.parse_source(spec)


def test_source_spec_parsing_and_duplicate_names():
    assert ab.parse_source("designed=service:designed:jarvis") == ab.Source(
        "designed", "service", "designed:jarvis")
    assert ab.parse_source("ref=folder:/tmp/a:b") == ab.Source("ref", "folder", "/tmp/a:b")
    with pytest.raises(ab.Refusal, match="must differ"):
        ab.parse_sources(["x=service:a", "x=service:b"])


@pytest.mark.parametrize("url", [
    "http://192.168.1.20:7863", "http://example.com:7863", "http://10.0.0.5", "http://[2001:db8::1]:7863"])
def test_non_loopback_url_refused_without_the_flag(tmp_path, capsys, url):
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1, extra=["--service-url", url]) != 0
    assert "--allow-remote" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("url, word", [
    ("http://[::1", "not a usable"),
    ("http://127.0.0.1:notaport", "not a usable"),
    ("http://x@127.0.0.1/", "user name"),
    ("http://user:secret@localhost:7863", "user name"),
    ("ftp://127.0.0.1", "not a usable"),
    ("127.0.0.1:7863", "not a usable"),
    ("http://127.0.0.1:7863/?token=secret", "query"),
    ("http://127.0.0.1:7863/base#secret", "query"),
    ("http://127.0.0.1:7863?", "query"),
])
def test_malformed_service_url_is_refused_in_one_line(tmp_path, capsys, url, word):
    out = tmp_path / "run"
    for extra in (["--service-url", url], ["--service-url", url, "--allow-remote"]):
        assert folder_run(tmp_path, out, 1, extra=extra) == 2
        err = capsys.readouterr().err
        assert word in err and "Traceback" not in err and len(err.strip().splitlines()) == 1
        assert "secret" not in err
    assert not out.exists()


def test_loopback_urls_are_accepted_and_the_flag_lifts_the_refusal():
    for url in ("http://127.0.0.1:7863", "http://localhost:7863", "http://[::1]:7863",
                "http://LOCALHOST:7863/"):
        ab.check_service_url(url, allow_remote=False)
    with pytest.raises(ab.Refusal):
        ab.check_service_url("http://192.168.1.20:7863", allow_remote=False)
    ab.check_service_url("http://192.168.1.20:7863", allow_remote=True)
    with pytest.raises(ab.Refusal):
        ab.check_service_url("ftp://127.0.0.1", allow_remote=True)


@pytest.mark.parametrize("flag", ["--timeout", "--max-seconds"])
def test_time_limits_must_be_positive(tmp_path, capsys, flag):
    assert folder_run(tmp_path, tmp_path / "run", 1, extra=[flag, "0"]) == 2
    assert flag in capsys.readouterr().err
    assert folder_run(tmp_path, tmp_path / "run", 1, extra=["--warm-seconds", "-1"]) == 2


# ---------------------------------------------------------------- the speech service

def test_service_source_uses_the_bots_request_and_wraps_pcm_as_24k_wav(tmp_path, fake, capsys):
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 0
    assert fake.other == []
    assert all(t == "application/json" for t in fake.types)
    assert fake.synth == (
        [{"text": t, "voice": "bm_test"} for t in SENTENCES]
        + [{"text": t, "voice": "designed:demo"} for t in SENTENCES])
    key = read_key(out)
    assert len(key["files"]) == 9
    voices = {"alpha": "bm_test", "charlie": "designed:demo"}
    for file, record in key["files"].items():
        if record["source"] == "bravo":
            continue
        assert "original_sha256" not in record
        with wave.open(str(out / file), "rb") as reader:
            assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (1, 2, 24000)
            frames = reader.readframes(reader.getnframes())
        assert frames == FakeSpeech.pcm_for(voices[record["source"]], SENTENCES[record["sentence"] - 1])
    assert key["sources"][0] == {"name": "alpha", "kind": "service", "voice": "bm_test",
                                 "service_url": fake.url}
    text = "".join(capsys.readouterr())
    assert not FILE_NAME.search(text)
    assert "bm_test" not in text and "designed:demo" not in text


def test_each_service_voice_is_warmed_first_and_warm_errors_are_ignored(tmp_path, fake):
    fake.warm_status = 500
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 0
    assert fake.warm == [{"voice": "bm_test"}, {"voice": "designed:demo"}]
    assert len(fake.synth) == 6


def test_a_voice_that_is_still_loading_is_waited_for(tmp_path, fake, capsys):
    fake.loading_calls = 2  # 503 loading, 503 loading, then audio
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 0
    assert [b["text"] for b in fake.synth[:3]] == [SENTENCES[0]] * 3  # the same request, retried
    assert len(fake.synth) == 8
    assert len(read_key(out)["files"]) == 9
    err = capsys.readouterr().err
    assert "still loading" in err and "bm_test" not in err


def test_a_voice_that_never_loads_aborts_after_warm_seconds(tmp_path, fake, capsys):
    fake.loading_always = True
    out = tmp_path / "run"
    started = time.monotonic()
    assert service_run(tmp_path, out, fake.url, extra=["--warm-seconds", "0.2"]) == 1
    assert time.monotonic() - started < 5
    err = capsys.readouterr().err
    assert "'alpha' failed on sentence 1" in err and "HTTP 503" in err and "--warm-seconds" in err
    assert len(fake.synth) >= 2
    assert not out.exists()


def test_a_503_that_is_not_loading_is_not_retried(tmp_path, fake, capsys):
    fake.fail_on_call = 1
    fake.fail_body = {"ok": False, "error": "voice 'x' is not ready (local synthesis failed)",
                      "state": "local synthesis failed"}
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 1
    assert len(fake.synth) == 1
    assert "local synthesis failed" in capsys.readouterr().err


@pytest.mark.parametrize("problem", ["status", "empty", "rate"])
def test_failing_service_aborts_and_leaves_no_output_folder(tmp_path, fake, capsys, problem):
    if problem == "status":
        fake.fail_on_call = 5      # charlie, sentence 2
        fake.fail_status = 500
    elif problem == "empty":
        fake.empty_on_call = 5
    else:
        fake.rate_header = "22050"
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 1
    assert not out.exists()
    assert no_staging_left(tmp_path)
    err = capsys.readouterr().err
    if problem == "rate":
        assert "'alpha' failed on sentence 1" in err and "22050" in err
    else:
        assert "'charlie' failed on sentence 2" in err
    if problem == "status":
        assert "HTTP 500" in err and "synthesis failed: boom" in err
    assert not FILE_NAME.search(err)


def test_failing_service_leaves_an_out_folder_that_existed_empty(tmp_path, fake):
    fake.fail_on_call = 1
    fake.fail_status = 500
    out = tmp_path / "run"
    out.mkdir()
    assert service_run(tmp_path, out, fake.url) == 1
    assert out.is_dir() and not any(out.iterdir())  # not created by the run, so not removed


def test_unreachable_service_aborts_and_leaves_no_output_folder(tmp_path, capsys):
    service = FakeSpeech()
    url = service.url
    service.close()  # nothing listens on that port now
    out = tmp_path / "run"
    assert service_run(tmp_path, out, url) == 1
    assert not out.exists()
    assert "'alpha' failed on sentence 1" in capsys.readouterr().err


def test_requests_ignore_proxy_settings(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://203.0.113.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://203.0.113.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert service_run(tmp_path, tmp_path / "run", fake.url) == 0
    assert len(fake.synth) == 6


def test_a_redirect_is_not_followed(tmp_path, fake, capsys):
    elsewhere = FakeSpeech()
    try:
        fake.redirect_to = elsewhere.url
        out = tmp_path / "run"
        assert service_run(tmp_path, out, fake.url) == 1
        assert "HTTP 302" in capsys.readouterr().err
        assert elsewhere.synth == [] and elsewhere.warm == [] and elsewhere.other == []
        assert len(fake.synth) == 1
        assert not out.exists()
    finally:
        elsewhere.close()


def test_an_odd_number_of_bytes_is_refused(tmp_path, fake, capsys):
    fake.body_override = b"\x01\x00" * 30 + b"\x01"
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 1
    assert "middle of a sample" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("how", ["length", "chunked"])
def test_a_truncated_body_is_refused_and_called_truncated(tmp_path, fake, capsys, how):
    fake.truncate = how
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 1
    err = capsys.readouterr().err
    assert "truncated" in err and "no answer" not in err
    assert "'alpha' failed on sentence 1" in err
    assert not out.exists()


def test_a_200_that_is_not_audio_is_refused(tmp_path, fake, capsys):
    fake.body_override = b'{"ok": true, "note": "even"}'  # even length, would pass as PCM
    fake.content_type = "application/json"
    out = tmp_path / "run"
    assert len(fake.body_override) % 2 == 0
    assert service_run(tmp_path, out, fake.url) == 1
    err = capsys.readouterr().err
    assert "application/json" in err and "application/octet-stream" in err
    assert not out.exists()


def test_a_200_with_no_content_type_is_accepted(tmp_path, fake):
    fake.content_type = None
    assert service_run(tmp_path, tmp_path / "run", fake.url) == 0


def test_a_silent_service_times_out_after_timeout_seconds(tmp_path, fake, capsys):
    fake.stall_s = 4
    out = tmp_path / "run"
    started = time.monotonic()
    code = ab.main([
        "--out", str(out), "--sentences", str(sentences_file(tmp_path)),
        "--service-url", fake.url, "--timeout", "0.3", "--warm-seconds", "0",
        "--source", "alpha=service:bm_test", "--source", "charlie=service:designed:demo"])
    elapsed = time.monotonic() - started
    assert code == 1
    assert elapsed < 3
    err = capsys.readouterr().err
    assert "--timeout" in err and "0.3" in err
    assert not out.exists()


def test_a_request_that_drags_on_stops_at_max_seconds(tmp_path, fake, capsys):
    fake.trickle = (2, 0.05, 100)  # 2 bytes every 50 ms for 5 s: never idle for long
    out = tmp_path / "run"
    started = time.monotonic()
    code = ab.main([
        "--out", str(out), "--sentences", str(sentences_file(tmp_path)),
        "--service-url", fake.url, "--timeout", "5", "--max-seconds", "0.4",
        "--source", "alpha=service:bm_test", "--source", "charlie=service:designed:demo"])
    elapsed = time.monotonic() - started
    assert code == 1
    assert elapsed < 3
    assert "--max-seconds" in capsys.readouterr().err
    assert not out.exists()


# ---------------------------------------------------------------- --reveal refusals

def test_reveal_refuses_without_scores(tmp_path, capsys):
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 9) == 0
    capsys.readouterr()
    assert ab.main(["--reveal", str(out)]) != 0
    captured = capsys.readouterr()
    assert "no scores.csv" in captured.err
    assert captured.out == ""
    assert "alpha" not in captured.err.replace(str(tmp_path), "")
    assert not FILE_NAME.search(captured.err)


def test_reveal_refuses_a_folder_that_is_not_a_run(tmp_path, capsys):
    assert ab.main(["--reveal", str(tmp_path)]) != 0
    assert "key.json" in capsys.readouterr().err
    (tmp_path / "key.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "scores.csv").write_text("file,score\n", encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) != 0
    assert "damaged" in capsys.readouterr().err


def _edit(change):
    def apply(key):
        change(key)
        return key
    return apply


@pytest.mark.parametrize("change", [
    _edit(lambda k: k.update(sentences=[], files={})),
    _edit(lambda k: k.update(sentences=[])),
    _edit(lambda k: k.update(sentences="one two three four")),
    _edit(lambda k: k.update(sentences=[1, 2, 3, 4])),
    _edit(lambda k: k.update(files={})),
    _edit(lambda k: k.update(files=[])),
    _edit(lambda k: k.update(sources=[])),
    _edit(lambda k: k.update(sources="alpha")),
    _edit(lambda k: k.update(sources=k["sources"][:1])),
    _edit(lambda k: k["sources"].__setitem__(0, "alpha")),
    _edit(lambda k: k["sources"][0].update(name=7)),
    _edit(lambda k: k["sources"][0].update(metrics_json=5)),
    _edit(lambda k: k["files"].pop("a3.wav")),
    _edit(lambda k: k["files"]["a3.wav"].update(sentence=9)),
    _edit(lambda k: k["files"]["a3.wav"].update(sentence=True)),
    _edit(lambda k: k["files"]["a3.wav"].update(source="nobody")),
    _edit(lambda k: k["files"].__setitem__("a3.wav", "alpha")),
    _edit(lambda k: k.pop("seed")),
    _edit(lambda k: k.update(version=2)),
    _edit(lambda k: k.update(version=[1])),
], ids=["nothing", "no-sentences", "sentences-string", "sentences-numbers", "no-files",
        "files-list", "no-sources", "sources-string", "one-source", "source-not-object",
        "source-name-number", "metrics-number", "file-missing", "sentence-out-of-range",
        "sentence-bool", "unknown-source", "file-not-object", "no-seed", "version-2",
        "version-list"])
def test_reveal_refuses_a_hand_edited_key_without_a_traceback(tmp_path, capsys, change):
    key = change(hand_made_run(tmp_path, EXAMPLE))
    (tmp_path / "key.json").write_text(json.dumps(key), encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "key.json" in captured.err and "Traceback" not in captured.err


def test_reveal_refuses_a_key_that_is_not_an_object(tmp_path, capsys):
    hand_made_run(tmp_path, EXAMPLE)
    for text in ("[]", "null", "3", '"key"'):
        (tmp_path / "key.json").write_text(text, encoding="utf-8")
        assert ab.main(["--reveal", str(tmp_path)]) == 2
        assert "key.json" in capsys.readouterr().err


@pytest.mark.parametrize("bad, reason", [
    (None, "no score yet (1): a5.wav"),
    ("", "no score yet (1): a5.wav"),
    ("0", "not a number from 1 to 5 (1): a5.wav ('0')"),
    ("6", "not a number from 1 to 5 (1): a5.wav ('6')"),
    ("5.5", "not a number from 1 to 5 (1): a5.wav ('5.5')"),
    ("-3", "not a number from 1 to 5 (1): a5.wav ('-3')"),
    ("good", "not a number from 1 to 5 (1): a5.wav ('good')"),
    ("nan", "not a number from 1 to 5 (1): a5.wav ('nan')"),
    ("1e0", "not a number from 1 to 5 (1): a5.wav ('1e0')"),
    ("3.٥", "not a number from 1 to 5 (1): a5.wav ('3.٥')"),
    ("٣", "not a number from 1 to 5 (1): a5.wav ('٣')"),
    ("3.", "not a number from 1 to 5 (1): a5.wav ('3.')"),
])
def test_reveal_refuses_a_missing_or_invalid_score(tmp_path, capsys, bad, reason):
    key = hand_made_run(tmp_path)
    rows = ["file,score"]
    for file in key["files"]:
        if file == "a5.wav":
            if bad is not None:
                rows.append(f"{file},{bad}")
        else:
            rows.append(f"{file},3")
    (tmp_path / "scores.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "nothing is revealed" in captured.err
    assert reason in captured.err
    for name in ("alpha", "bravo", "charlie"):  # files are named; what they are is not
        assert name not in captured.err


def test_reveal_refusal_lists_every_problem_by_file_name(tmp_path, capsys):
    hand_made_run(tmp_path)
    (tmp_path / "scores.csv").write_text(
        "file,score\na1.wav,4\na2.wav,9\na3.wav,2\na3.wav,3\na99.wav,4\na10.wav,x\n",
        encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "no score yet (8): a4.wav, a5.wav, a6.wav, a7.wav, a8.wav, a9.wav, a11.wav, a12.wav" in err
    assert "not a number from 1 to 5 (2): a2.wav ('9'), a10.wav ('x')" in err
    assert "listed more than once (1): a3.wav" in err
    assert "not a clip in this run (1): a99.wav" in err


def test_reveal_refuses_scores_without_the_header(tmp_path, capsys):
    hand_made_run(tmp_path)
    (tmp_path / "scores.csv").write_text("a1.wav,4\na2.wav,3\n", encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) == 2
    assert "file,score" in capsys.readouterr().err
    (tmp_path / "scores.csv").write_text("", encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) == 2


def example_csv(header: str = "file,score", extra_column: str = "") -> str:
    key_files = {}
    number = 0
    for sentence in range(1, 5):
        for name in ("alpha", "bravo", "charlie"):
            number += 1
            key_files[f"a{number}.wav"] = EXAMPLE[(sentence, name)]
    return header + "\n" + "".join(f"{f},{s}{extra_column}\n" for f, s in key_files.items())


def test_scores_with_a_bom_on_the_file_column_are_read(tmp_path, capsys):
    hand_made_run(tmp_path)
    # Excel's "CSV UTF-8": the BOM sits right in front of the header's first name, `file`.
    (tmp_path / "scores.csv").write_bytes(b"\xef\xbb\xbf" + example_csv().encode("utf-8"))
    assert (tmp_path / "scores.csv").read_bytes().startswith(b"\xef\xbb\xbffile,score")
    assert ab.main(["--reveal", str(tmp_path)]) == 0
    assert "  bravo    3.750  4" in capsys.readouterr().out


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_scores_saved_as_utf16_with_a_bom_are_read(tmp_path, capsys, encoding):
    hand_made_run(tmp_path)
    text = example_csv()
    if encoding == "utf-16":
        raw = text.encode("utf-16")  # Python writes the BOM itself
    else:
        bom = b"\xff\xfe" if encoding == "utf-16-le" else b"\xfe\xff"
        raw = bom + text.encode(encoding)
    (tmp_path / "scores.csv").write_bytes(raw)
    assert ab.main(["--reveal", str(tmp_path)]) == 0
    assert "  bravo    3.750  4" in capsys.readouterr().out


@pytest.mark.parametrize("raw", [
    example_csv("file,score,note", ",café").encode("latin-1"),  # one Latin-1 byte, ignored column
    example_csv().encode("utf-16-le"),                               # UTF-16 with no BOM
    b"\xff\xfe" + example_csv().encode("utf-16-le")[:-1],            # UTF-16 BOM, then broken
    b"\xff\xfe\x00\x00" + example_csv().encode("utf-32-le"),         # UTF-32
], ids=["latin-1", "utf-16-no-bom", "utf-16-broken", "utf-32"])
def test_scores_in_another_encoding_are_refused_not_crashed(tmp_path, capsys, raw):
    hand_made_run(tmp_path)
    (tmp_path / "scores.csv").write_bytes(raw)
    assert ab.main(["--reveal", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""  # never a partial reveal
    assert "CSV UTF-8" in captured.err and "Traceback" not in captured.err
    for name in ("alpha", "bravo", "charlie"):
        assert name not in captured.err


def test_scores_header_may_say_filename(tmp_path, capsys):
    hand_made_run(tmp_path)
    (tmp_path / "scores.csv").write_text(example_csv("filename,score"), encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) == 0
    assert "  bravo    3.750  4" in capsys.readouterr().out
    # With both columns present, `file` is the one read.
    rows = example_csv("file,score").splitlines()
    both = ["filename,file,score"] + ["zzz," + row for row in rows[1:]]
    (tmp_path / "scores.csv").write_text("\n".join(both) + "\n", encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) == 0


# ---------------------------------------------------------------- --reveal arithmetic

def test_reveal_arithmetic_on_the_hand_computed_example(tmp_path):
    key = hand_made_run(tmp_path, EXAMPLE)
    result = ab.summarize(key, ab.read_scores(tmp_path, key["files"].keys()))
    assert result["means"] == {"alpha": (3.5, 4), "bravo": (3.75, 4), "charlie": (3.5, 4)}
    assert result["winners"] == {
        1: ["alpha"], 2: ["alpha", "bravo"], 3: ["bravo", "charlie"],
        4: ["alpha", "bravo", "charlie"]}
    assert result["outright"] == {"alpha": 1, "bravo": 0, "charlie": 0}
    assert result["tied_sentences"] == 3
    assert result["head_to_head"] == {
        ("alpha", "bravo"): (1, 1, 2),
        ("alpha", "charlie"): (2, 1, 1),
        ("bravo", "charlie"): (1, 1, 2),
    }


def test_reveal_prints_the_example_and_does_not_break_ties(tmp_path, capsys):
    hand_made_run(tmp_path, EXAMPLE)
    assert ab.main(["--reveal", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    out = captured.out
    assert captured.err == ""
    assert "4 sentences, 3 sources, 12 clips, seed 5." in out
    assert "  alpha    3.500  4" in out
    assert "  bravo    3.750  4" in out
    assert "  charlie  3.500  4" in out
    assert "  1. alpha  [alpha 5 (a1.wav), bravo 3 (a2.wav), charlie 4 (a3.wav)]" in out
    assert "  2. tie: alpha, bravo  [" in out
    assert "  3. tie: bravo, charlie  [" in out
    assert "  4. tie: alpha, bravo, charlie  [" in out
    assert "Sentences won outright: alpha 1, bravo 0, charlie 0. Tied sentences: 3." in out
    assert "  alpha vs bravo: alpha 1, bravo 1, ties 2" in out
    assert "  alpha vs charlie: alpha 2, charlie 1, ties 1" in out
    assert "  bravo vs charlie: bravo 1, charlie 1, ties 2" in out


def test_scores_file_copied_from_the_sheet_is_accepted(tmp_path, capsys):
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 31) == 0
    key = read_key(out)
    with open(out / "sheet.csv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    with open(out / "scores.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sentence", "text", "file", "score"])
        for row in rows:
            score = "4.5" if key["files"][row["file"]]["source"] == "alpha" else " 2 "
            writer.writerow([row["sentence"], row["text"], row["file"].replace(".wav", "").upper(), score])
        writer.writerow(["", "", "", ""])
    capsys.readouterr()
    assert ab.main(["--reveal", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "  alpha   4.500  3" in printed and "  bravo   2.000  3" in printed
    assert "alpha vs bravo: alpha 3, bravo 0, ties 0" in printed
    # The plan's own spelling of the command, `--reveal --out DIR`, works too.
    assert ab.main(["--reveal", "--out", str(out)]) == 0
    assert capsys.readouterr().out == printed


def test_metrics_json_is_echoed_and_never_computed(tmp_path, capsys):
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    # Odd spacing, a repeated name, 0.410, 2.70e-1 and 1.83e3, and a non-ASCII
    # unit: a parse and re-write would change every one of them.
    supplied = ('{"time_to_first_audio_s":   0.410,\n "real_time_factor": 2.70e-1, '
                '"peak_memory_mb": 1.83e3,\n "peak_memory_mb": 1830, "unit": "µs"}')
    (tmp_path / "alpha" / "metrics.json").write_bytes((supplied + "\n").encode("utf-8"))
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 13) == 0
    key = read_key(out)
    assert key["sources"][0]["metrics_json"] == supplied + "\n"
    assert key["sources"][1]["metrics_json"] is None
    assert "metrics.json" not in {p.name for p in out.iterdir()}  # only inside the key
    (out / "scores.csv").write_text(
        "file,score\n" + "".join(f"{f},3\n" for f in key["files"]), encoding="utf-8")
    capsys.readouterr()
    assert ab.main(["--reveal", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "  alpha:\n" + supplied + "\n" in printed
    assert "  bravo: no metrics.json" in printed
    assert "nothing here is computed" in printed


@pytest.mark.parametrize("raw, word", [
    (b'{"note": "caf\xe9"}', "UTF-8"),
    (b"\xff\xfe{\x00}\x00", "UTF-8"),
    (b'{"time_to_first_audio_s": 0.41, "note": "unfinished', "JSON"),
    (b"", "JSON"),
    (b"\xef\xbb\xbf{}", "JSON"),
], ids=["latin-1", "utf-16", "broken-json", "empty", "bom"])
def test_metrics_json_that_is_not_utf8_json_refuses_before_the_run(tmp_path, capsys, raw, word):
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    (tmp_path / "bravo" / "metrics.json").write_bytes(raw)
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 13) == 2
    err = capsys.readouterr().err
    assert "'bravo'" in err and "metrics.json" in err and word in err and "Traceback" not in err
    assert not out.exists()


def test_reveal_does_not_take_sources(tmp_path, capsys):
    hand_made_run(tmp_path, EXAMPLE)
    assert ab.main(["--reveal", str(tmp_path), "--source", "x=service:y"]) == 2
    assert ab.main(["--reveal"]) == 2
    assert capsys.readouterr().out == ""


def test_help_says_what_the_fixes_promise(capsys):
    with pytest.raises(SystemExit) as stopped:
        ab.main(["--help"])
    assert stopped.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    for phrase in ("symbolic link", "is replaced by the finished run", "filename",
                   "--max-seconds", "--warm-seconds", "CSV UTF-8", "16- or 24-bit PCM",
                   "not standing in", "exits 1"):
        assert phrase in text
    assert "never removes a folder it did not create" not in text  # not true of an empty --out


# ---------------------------------------------------------------- re-review (PR #489)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "tts_ab.py"


@pytest.mark.parametrize("flag", ["--timeout", "--max-seconds", "--warm-seconds"])
@pytest.mark.parametrize("value", ["inf", "1e400", "-inf", "nan", "1e12"])
def test_l1_limits_that_are_not_sensible_numbers_are_refused(tmp_path, fake, capsys, flag, value):
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url, extra=[f"{flag}={value}"]) == 2
    err = capsys.readouterr().err
    assert flag in err and "Traceback" not in err and len(err.strip().splitlines()) == 1
    assert fake.synth == [] and fake.warm == [] and not out.exists()


DRIVER = """
import importlib.util, sys, time
spec = importlib.util.spec_from_file_location("tts_ab", sys.argv[1])
ab = importlib.util.module_from_spec(spec); sys.modules["tts_ab"] = ab; spec.loader.exec_module(ab)
def stuck(*args, **kwargs):          # the clips and the sheet are in the staging folder by now
    print("WRITING", flush=True)
    time.sleep(60)
ab.readme_text = stuck
raise SystemExit(ab.main(sys.argv[2:]))
"""


@pytest.mark.parametrize("signum, code", [(signal.SIGTERM, 143), (signal.SIGHUP, 129),
                                          (signal.SIGINT, 130)])
def test_l2_a_real_signal_while_writing_removes_the_staging_folder(tmp_path, signum, code):
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    work = tmp_path / "work"
    work.mkdir()
    out = work / "run"
    process = subprocess.Popen(
        [sys.executable, "-c", DRIVER, str(SCRIPT), "--out", str(out),
         "--sentences", str(sentences_file(tmp_path)),
         "--source", f"alpha=folder:{tmp_path / 'alpha'}",
         "--source", f"bravo=folder:{tmp_path / 'bravo'}"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        while True:
            line = process.stdout.readline()
            assert line, process.stderr.read()
            if line.strip() == "WRITING":
                break
        staged = [p for p in work.iterdir() if p.name.startswith(".tts_ab-")]
        assert len(staged) == 1 and any(staged[0].glob("a*.wav"))  # really mid-write
        process.send_signal(signum)
        _, err = process.communicate(timeout=20)
    finally:
        process.kill()
    assert process.returncode == code
    assert list(work.iterdir()) == []  # no staging folder, no --out
    assert "Traceback" not in err and len(err.strip().splitlines()) == 1


def test_l2_signal_handlers_are_put_back_after_main(tmp_path):
    def mine(signum, frame):
        pass

    before = (signal.signal(signal.SIGTERM, mine), signal.signal(signal.SIGHUP, mine))
    try:
        assert folder_run(tmp_path, tmp_path / "run", 1) == 0
        assert signal.getsignal(signal.SIGTERM) is mine and signal.getsignal(signal.SIGHUP) is mine
    finally:
        signal.signal(signal.SIGTERM, before[0])
        signal.signal(signal.SIGHUP, before[1])


def test_l3_a_parent_that_cannot_hold_the_run_is_refused_before_any_request(
        tmp_path, fake, capsys, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(ab.tempfile, "mkdtemp", denied)
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 2
    err = capsys.readouterr().err
    assert "Permission denied" in err and len(err.strip().splitlines()) == 1
    assert fake.synth == [] and fake.warm == []  # found out before the service was asked


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to a read-only folder")
def test_l3_a_read_only_parent_is_refused_before_any_request(tmp_path, fake, capsys):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    try:
        assert service_run(tmp_path, locked / "run", fake.url) == 2
        assert fake.synth == [] and fake.warm == []
    finally:
        locked.chmod(0o755)


def test_l4_out_that_is_the_current_folder_or_above_it_is_refused(tmp_path, capsys, monkeypatch):
    here = tmp_path / "here"
    inner = here / "inner"
    inner.mkdir(parents=True)
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    monkeypatch.chdir(here)
    (inner).rmdir()
    for spelling in (".", str(here), "../here"):
        assert folder_run(tmp_path, Path(spelling), 1) == 2
        err = capsys.readouterr().err
        assert "not standing in" in err and len(err.strip().splitlines()) == 1
        assert here.is_dir() and not any(here.iterdir())
        assert os.stat(".").st_ino == here.stat().st_ino  # the shell's folder is still the real one
    inner.mkdir()
    monkeypatch.chdir(inner)
    for spelling in ("..", str(here)):       # an ancestor of where we stand (non-empty: refused anyway)
        assert folder_run(tmp_path, Path(spelling), 1) == 2
    capsys.readouterr()
    assert folder_run(tmp_path, Path("run"), 1) == 0  # a folder below is fine
    assert (inner / "run" / "key.json").is_file()


def test_l5_bytes_after_the_standard_fmt_fields_do_not_reach_the_clip(tmp_path):
    originals = [
        riff([(b"fmt ", fmt_pcm() + SECRET + b"!"), (b"data", SAMPLES)]),            # 16 + extra
        riff([(b"fmt ", fmt_pcm() + b"\x00\x00"), (b"data", SAMPLES)]),              # 18, cbSize 0
        riff([(b"fmt ", struct.pack("<HHIIHH", 1, 1, 16000, 0x41424344, 2, 16)),     # odd byte rate
              (b"data", SAMPLES)]),
    ]
    out = tmp_path / "run"
    assert run_with(tmp_path, originals, out) == 0
    for file, record in read_key(out)["files"].items():
        if record["source"] != "alpha":
            continue
        written = (out / file).read_bytes()
        assert written == riff([(b"fmt ", fmt_pcm()), (b"data", SAMPLES)])
        assert SECRET not in written and b"DCBA" not in written
        assert record["audio_sha256"] == sha(SAMPLES)
        assert record["original_sha256"] == sha(originals[record["sentence"] - 1])


def test_l5_extensible_fmt_is_written_as_the_canonical_40_bytes(tmp_path):
    audio = bytes(range(60)) * 2
    base = fmt_extensible()
    padded = base[:16] + struct.pack("<H", 22 + len(SECRET)) + base[18:] + SECRET  # cbSize 39
    out = tmp_path / "run"
    assert run_with(tmp_path, [riff([(b"fmt ", padded), (b"data", audio)])] * 3, out) == 0
    for file, record in read_key(out)["files"].items():
        if record["source"] == "alpha":
            written = (out / file).read_bytes()
            assert written == riff([(b"fmt ", base), (b"data", audio)])
            assert record["audio_sha256"] == sha(audio)
    with pytest.raises(ab.WavProblem, match="fmt chunk"):
        ab.parse_wav(riff([(b"fmt ", base[:38]), (b"data", audio)]))


def test_l6_reveal_survives_a_terminal_that_cannot_show_the_text(tmp_path):
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    (tmp_path / "alpha" / "metrics.json").write_bytes('{"unit": "µs ☃"}'.encode("utf-8"))
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 13) == 0
    (out / "scores.csv").write_text(
        "file,score\n" + "".join(f"{f},3\n" for f in read_key(out)["files"]), encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="ascii:strict")
    done = subprocess.run([sys.executable, str(SCRIPT), "--reveal", str(out)],
                          env=env, capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert b'{"unit": "\\xb5s \\u2603"}' in done.stdout
    assert b"Traceback" not in done.stderr


def test_n2_a_voice_that_failed_to_load_is_named_as_failed(tmp_path, fake, capsys):
    fake.loading_always = True
    fake.health = {"ok": True, "designed": {"bm_test": "failed: model file\n  missing"}}
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url, extra=["--warm-seconds", "0.1"]) == 1
    err = capsys.readouterr().err
    assert fake.health_calls >= 1
    assert "failed: model file missing" in err and "--warm-seconds" in err
    assert len([ln for ln in err.splitlines() if ln.startswith("tts_ab:")]) == 1


def test_n2_health_trouble_does_not_change_the_error(tmp_path, fake, capsys):
    fake.loading_always = True
    fake.health = {"ok": True, "designed": {"bm_test": "loading"}}
    assert service_run(tmp_path, tmp_path / "run", fake.url, extra=["--warm-seconds", "0.1"]) == 1
    err = capsys.readouterr().err
    assert "HTTP 503" in err and "failed" not in err.replace("failed on sentence", "")


def test_n3_a_chunk_id_with_unprintable_bytes_is_shown_escaped(tmp_path, capsys):
    bad = GOOD + b"\x00\x1bab" + struct.pack("<I", 5000) + b"xx"
    bad = bad[:4] + struct.pack("<I", len(bad) - 8) + bad[8:]
    tagged_folder(tmp_path, "alpha", [GOOD, bad, GOOD])
    assert folder_run(tmp_path, tmp_path / "run", 1) == 2
    err = capsys.readouterr().err
    assert "\x00" not in err and "\x1b" not in err
    assert "\\x00\\x1bab" in err and "truncated" in err


def test_n7_a_csv_the_reader_rejects_gets_its_own_message(tmp_path, capsys):
    hand_made_run(tmp_path)
    (tmp_path / "scores.csv").write_text("file,score\na1.wav," + "9" * 200000 + "\n", encoding="utf-8")
    assert ab.main(["--reveal", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "could not be read as a CSV file" in captured.err and "UTF-8" not in captured.err
    assert len(captured.err.strip().splitlines()) == 1


@pytest.mark.parametrize("raw", [
    b"garbage line one\r\nline two\r\n\r\n",
    b"HTTP/1.1 500 very\tbad\r\nContent-Type: application/json\r\nContent-Length: 34\r\n"
    b"Connection: close\r\n\r\n" + b'{"error": "line one\\nline two\\r\\n3"}',
], ids=["bad-status-line", "newlines-in-error"])
def test_n8_text_from_the_server_stays_on_one_line(tmp_path, fake, capsys, raw):
    fake.raw_reply = raw
    assert service_run(tmp_path, tmp_path / "run", fake.url) == 1
    err = capsys.readouterr().err
    lines = [ln for ln in err.splitlines() if not ln.startswith("Speech service:")]
    assert len(lines) == 1 and lines[0].startswith("tts_ab: source 'alpha' failed on sentence 1")


# ---------------------------------------------------------------- review of 7ff1fdf4

def test_m1_a_load_that_fails_is_named_even_though_each_request_restarts_it(tmp_path, fake, capsys):
    """The real service turns `failed` back into `loading` on every /synthesize,
    so the reason is only visible on /health between two requests."""
    fake.designed = {"designed:demo": "cold"}
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url, extra=["--warm-seconds", "0.6"]) == 1
    err = capsys.readouterr().err
    assert "'charlie' failed on sentence 1" in err and "HTTP 503" in err
    assert "failed: weights missing" in err and "--warm-seconds" in err
    assert fake.health_calls >= 2 and not out.exists()


def test_m1_no_reason_is_invented_when_health_never_showed_one(tmp_path, fake, capsys):
    fake.designed = {"designed:demo": "cold"}
    fake.load_fail_after = 30  # still loading when the wait runs out
    assert service_run(tmp_path, tmp_path / "run", fake.url, extra=["--warm-seconds", "0.2"]) == 1
    err = capsys.readouterr().err
    assert "HTTP 503" in err and "weights" not in err and "reports the voice" not in err


SLOW_DRIVER = DRIVER.replace(
    'ab.readme_text = stuck',
    """ab.readme_text = stuck
real_rmtree = ab.shutil.rmtree
def slow_rmtree(*args, **kwargs):
    print("CLEANING", flush=True)
    time.sleep(1.5)
    real_rmtree(*args, **kwargs)
ab.shutil.rmtree = slow_rmtree""")


def _start(driver, tmp_path, work, **popen):
    if not (tmp_path / "alpha").exists():
        make_folder(tmp_path, "alpha", 10)
        make_folder(tmp_path, "bravo", 50)
    work.mkdir()
    return subprocess.Popen(
        [sys.executable, "-c", driver, str(SCRIPT), "--out", str(work / "run"),
         "--sentences", str(sentences_file(tmp_path)),
         "--source", f"alpha=folder:{tmp_path / 'alpha'}",
         "--source", f"bravo=folder:{tmp_path / 'bravo'}"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **popen)


def _wait_for(process, word):
    while True:
        line = process.stdout.readline()
        assert line, process.stderr.read()
        if line.strip() == word:
            return


def test_m2_a_sighup_that_was_ignored_stays_ignored(tmp_path):
    """Under nohup SIGHUP arrives already ignored; the run must not die of it."""
    work = tmp_path / "work"
    process = _start(DRIVER, tmp_path, work,
                     preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
    try:
        _wait_for(process, "WRITING")
        process.send_signal(signal.SIGHUP)
        time.sleep(0.7)
        assert process.poll() is None  # still running
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=20)
    finally:
        process.kill()
    assert process.returncode == 143
    assert list(work.iterdir()) == []


@pytest.mark.parametrize("first, code", [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_l1_more_signals_during_clean_up_do_not_stop_it(tmp_path, first, code):
    work = tmp_path / "work"
    process = _start(SLOW_DRIVER, tmp_path, work)
    try:
        _wait_for(process, "WRITING")
        process.send_signal(first)
        _wait_for(process, "CLEANING")
        for again in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            process.send_signal(again)
            time.sleep(0.1)
        _, err = process.communicate(timeout=20)
    finally:
        process.kill()
    assert process.returncode == code
    assert list(work.iterdir()) == []  # the staging folder was removed all the same
    assert "Traceback" not in err


def test_a_run_refused_for_its_arguments_never_touches_the_parent_of_out(tmp_path, monkeypatch, capsys):
    made = []
    real = ab.tempfile.mkdtemp

    def spy(*args, **kwargs):
        made.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(ab.tempfile, "mkdtemp", spy)
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50, count=2)          # wrong number of WAVs
    assert folder_run(tmp_path, tmp_path / "run", 1) == 2
    (tmp_path / "bravo" / "03.wav").write_bytes(b"junk")  # an unusable WAV
    assert folder_run(tmp_path, tmp_path / "run", 1) == 2
    write_wav(tmp_path / "bravo" / "03.wav", 9)
    assert folder_run(tmp_path, tmp_path / "run", 1, extra=["--sentences", str(tmp_path / "no.txt")]) == 2
    assert made == []
    assert folder_run(tmp_path, tmp_path / "run", 1) == 0
    assert len(made) == 2


def test_a_handler_installed_from_c_is_not_restored_with_none(tmp_path, monkeypatch):
    real = signal.signal

    def from_c(signum, handler):
        real(signum, handler)
        return None  # what signal.signal returns when the old handler was not set from Python

    monkeypatch.setattr(ab.signal, "signal", from_c)
    try:
        assert folder_run(tmp_path, tmp_path / "run", 1) == 0  # must not raise TypeError
    finally:
        monkeypatch.undo()
        real(signal.SIGTERM, signal.SIG_DFL)
        real(signal.SIGHUP, signal.SIG_DFL)
        real(signal.SIGINT, signal.default_int_handler)


def test_output_error_modes_are_put_back_after_main(tmp_path, monkeypatch):
    import io
    out = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
    err = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="replace")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    assert ab.main(["--reveal", str(tmp_path / "nothing")]) == 2
    assert (out.errors, err.errors) == ("strict", "replace")


def test_control_characters_from_the_server_are_escaped(tmp_path, fake, capsys):
    fake.fail_on_call = 1
    fake.fail_status = 500
    fake.fail_body = {"ok": False, "error": "bad \x1b[31mred\x07 \x9b2J thing\x7f"}
    assert service_run(tmp_path, tmp_path / "run", fake.url) == 1
    err = capsys.readouterr().err
    for raw in ("\x1b", "\x07", "\x9b", "\x7f"):
        assert raw not in err
    assert "\\x1b[31mred\\x07 \\x9b2J thing\\x7f" in err


def test_extensible_valid_bits_and_channel_mask_are_kept(tmp_path):
    audio = bytes(range(60)) * 2
    fmt = fmt_extensible(valid=20, mask=0x60F)
    out = tmp_path / "run"
    assert run_with(tmp_path, [riff([(b"fmt ", fmt + b"xx"), (b"data", audio)])] * 3, out) == 0
    for file, record in read_key(out)["files"].items():
        if record["source"] == "alpha":
            written = (out / file).read_bytes()
            assert written == riff([(b"fmt ", fmt), (b"data", audio)])
            assert struct.unpack("<HI", written[38:44]) == (20, 0x60F)


def test_out_above_the_current_folder_is_refused_as_such(tmp_path, capsys, monkeypatch):
    here = tmp_path / "here"
    inner = here / "inner" / "deeper"
    inner.mkdir(parents=True)
    monkeypatch.chdir(inner)
    for spelling in ("../..", str(here), "..", str(here / "inner")):
        assert folder_run(tmp_path, Path(spelling), 1) == 2
        assert "not standing in" in capsys.readouterr().err  # not merely "not empty"
    sibling = here / "inner2"   # shares a name prefix with an ancestor but is not one
    sibling.mkdir()
    assert folder_run(tmp_path, sibling, 1) == 0
