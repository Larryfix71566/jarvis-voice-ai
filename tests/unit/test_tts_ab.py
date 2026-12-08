"""WS-44, closure plan 10.9 package 4: scripts/tts_ab.py, the blind listening
test. No audio hardware and no real speech service: folder sources are tiny
WAV files written with `wave`, and the service is an http.server on a loopback
port the OS picks. (tests/unit/test_local_tts_client.py fakes the service with
aiohttp inside the event loop; the script calls it with blocking urllib, so
that helper cannot serve it.)"""
from __future__ import annotations

import csv
import importlib.util
import json
import re
import sys
import threading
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


class FakeSpeech:
    """Stands in for services/mortimer-speech: POST /synthesize only."""

    def __init__(self):
        self.requests: list[dict] = []
        self.fail_on_call: int | None = None  # 1-based count of the request to fail
        self.fail_status = 503
        self.empty_on_call: int | None = None
        self.rate_header = "24000"
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep pytest output quiet
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"path": self.path, "body": body,
                                      "type": self.headers.get("Content-Type")})
                call = len(fake.requests)
                if call == fake.fail_on_call:
                    data = json.dumps({"ok": False, "error": "voice is loading"}).encode()
                    self.send_response(fake.fail_status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                pcm = b"" if call == fake.empty_on_call else fake.pcm_for(body["voice"], body["text"])
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("X-Sample-Rate", fake.rate_header)
                self.send_header("Content-Length", str(len(pcm)))
                self.end_headers()
                self.wfile.write(pcm)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @staticmethod
    def pcm_for(voice: str, text: str) -> bytes:
        return bytes([len(voice), 0]) * 30 + bytes([len(text) % 250, 0]) * 30

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def fake():
    service = FakeSpeech()
    yield service
    service.close()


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
    # Each clip is the right source's file for that sentence, byte for byte.
    for file, record in key["files"].items():
        original = tmp_path / record["source"] / f"{record['sentence']:02d}.wav"
        assert record["original_file"] == original.name
        assert (out / file).read_bytes() == original.read_bytes()


def test_folder_wavs_are_copied_untouched_whatever_their_format(tmp_path):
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
    readme = (out / "README.txt").read_text(encoding="utf-8")
    assert "file,score" in readme and "byte-for-byte" in readme and "key.json" in readme


def test_generation_prints_counts_and_the_folder_only(tmp_path, capsys):
    out = tmp_path / "blind"
    assert folder_run(tmp_path, out, 987654321) == 0
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert str(out) in captured.out
    assert "Clips: 6" in captured.out
    assert not FILE_NAME.search(text)           # no clip is named at all
    assert "987654321" not in text              # nor the seed
    for line in text.splitlines():              # a source name appears only inside a path
        cleaned = line.replace(str(tmp_path), "")
        assert "alpha" not in cleaned and "bravo" not in cleaned


def test_sentences_file_skips_blank_lines_and_comments(tmp_path):
    path = tmp_path / "s.txt"
    path.write_text("\n# comment\nOne.\n\n   # indented comment\n  Two.  \n", encoding="utf-8")
    assert ab.load_sentences(str(path)) == ["One.", "Two."]
    assert len(ab.load_sentences(None)) == 8
    assert len(set(ab.load_sentences(None))) == 8


def test_folder_files_are_matched_in_number_order(tmp_path):
    folder = tmp_path / "many"
    folder.mkdir()
    for i in range(1, 12):
        write_wav(folder / f"clip{i}.wav", i)  # clip10 must follow clip9, not clip1
    (folder / "._clip1.wav").write_bytes(b"not audio")  # a macOS sidecar file is skipped
    (folder / "notes.txt").write_text("ignored", encoding="utf-8")
    clips, metrics = ab.read_folder_source(ab.Source("many", "folder", str(folder)), 11)
    assert [name for name, _ in clips] == [f"clip{i}.wav" for i in range(1, 12)]
    assert metrics is None


# ---------------------------------------------------------------- refusals before a run

def test_folder_count_mismatch_refuses_and_names_both_counts(tmp_path, capsys):
    make_folder(tmp_path, "alpha", 10, count=3)
    make_folder(tmp_path, "bravo", 50, count=2)
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1) != 0
    err = capsys.readouterr().err
    assert "bravo" in err and "2 WAV files" in err and "3 sentences" in err
    assert not out.exists()


def test_unreadable_or_empty_folder_wav_refuses(tmp_path, capsys):
    make_folder(tmp_path, "alpha", 10)
    make_folder(tmp_path, "bravo", 50)
    (tmp_path / "bravo" / "02.wav").write_bytes(b"this is not a wav file")
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1) != 0
    assert "02.wav" in capsys.readouterr().err
    assert not out.exists()
    write_wav(tmp_path / "bravo" / "02.wav", 1, frames=0)
    assert folder_run(tmp_path, out, 1) != 0
    assert "no audio" in capsys.readouterr().err
    assert not out.exists()


def test_non_empty_out_refuses_and_is_left_alone(tmp_path, capsys):
    out = tmp_path / "run"
    assert folder_run(tmp_path, out, 1) == 0
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    assert folder_run(tmp_path, out, 2) != 0
    assert "never overwritten" in capsys.readouterr().err
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before
    # A file in the way refuses too; an empty folder is accepted.
    blocker = tmp_path / "a_file"
    blocker.write_text("x", encoding="utf-8")
    assert folder_run(tmp_path, blocker, 2) != 0
    assert blocker.read_text(encoding="utf-8") == "x"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert folder_run(tmp_path, empty, 2) == 0
    assert (empty / "key.json").is_file()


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


def test_loopback_urls_are_accepted_and_the_flag_lifts_the_refusal():
    for url in ("http://127.0.0.1:7863", "http://localhost:7863", "http://[::1]:7863",
                "http://LOCALHOST:7863/"):
        ab.check_service_url(url, allow_remote=False)
    with pytest.raises(ab.Refusal):
        ab.check_service_url("http://192.168.1.20:7863", allow_remote=False)
    ab.check_service_url("http://192.168.1.20:7863", allow_remote=True)
    with pytest.raises(ab.Refusal):
        ab.check_service_url("ftp://127.0.0.1", allow_remote=True)


# ---------------------------------------------------------------- the speech service

def service_run(tmp_path: Path, out: Path, url: str, seed: int = 4) -> int:
    if not (tmp_path / "bravo").exists():
        make_folder(tmp_path, "bravo", 50)
        sentences_file(tmp_path)
    return ab.main([
        "--out", str(out), "--seed", str(seed), "--sentences", str(tmp_path / "sentences.txt"),
        "--service-url", url, "--timeout", "5",
        "--source", "alpha=service:bm_test",
        "--source", f"bravo=folder:{tmp_path / 'bravo'}",
        "--source", "charlie=service:designed:demo",
    ])


def test_service_source_uses_the_bots_request_and_wraps_pcm_as_24k_wav(tmp_path, fake, capsys):
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 0
    assert [r["path"] for r in fake.requests] == ["/synthesize"] * 6
    assert all(r["type"] == "application/json" for r in fake.requests)
    assert [r["body"] for r in fake.requests] == (
        [{"text": t, "voice": "bm_test"} for t in SENTENCES]
        + [{"text": t, "voice": "designed:demo"} for t in SENTENCES])
    key = read_key(out)
    assert len(key["files"]) == 9
    voices = {"alpha": "bm_test", "charlie": "designed:demo"}
    for file, record in key["files"].items():
        if record["source"] == "bravo":
            continue
        with wave.open(str(out / file), "rb") as reader:
            assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (1, 2, 24000)
            frames = reader.readframes(reader.getnframes())
        assert frames == FakeSpeech.pcm_for(voices[record["source"]], SENTENCES[record["sentence"] - 1])
    assert key["sources"][0] == {"name": "alpha", "kind": "service", "voice": "bm_test",
                                 "service_url": fake.url}
    text = "".join(capsys.readouterr())
    assert not FILE_NAME.search(text)
    assert "bm_test" not in text and "designed:demo" not in text


@pytest.mark.parametrize("problem", ["status", "empty", "rate"])
def test_failing_service_aborts_and_leaves_no_output_folder(tmp_path, fake, capsys, problem):
    if problem == "status":
        fake.fail_on_call = 5      # charlie, sentence 2
    elif problem == "empty":
        fake.empty_on_call = 5
    else:
        fake.rate_header = "22050"
    out = tmp_path / "run"
    assert service_run(tmp_path, out, fake.url) == 1
    assert not out.exists()
    err = capsys.readouterr().err
    if problem == "rate":
        assert "'alpha' failed on sentence 1" in err and "22050" in err
    else:
        assert "'charlie' failed on sentence 2" in err
    if problem == "status":
        assert "HTTP 503" in err and "voice is loading" in err
    assert not FILE_NAME.search(err)


def test_failing_service_removes_an_out_folder_that_existed_empty(tmp_path, fake):
    fake.fail_on_call = 1
    out = tmp_path / "run"
    out.mkdir()
    assert service_run(tmp_path, out, fake.url) == 1
    assert not out.exists()


def test_unreachable_service_aborts_and_leaves_no_output_folder(tmp_path, capsys):
    service = FakeSpeech()
    url = service.url
    service.close()  # nothing listens on that port now
    out = tmp_path / "run"
    assert service_run(tmp_path, out, url) == 1
    assert not out.exists()
    assert "'alpha' failed on sentence 1" in capsys.readouterr().err


def test_a_write_failure_removes_the_partial_folder(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(ab, "readme_text", broken)  # clips and the sheet are written by then
    out = tmp_path / "run"
    with pytest.raises(OSError):
        folder_run(tmp_path, out, 1)
    assert not out.exists()


def test_requests_ignore_proxy_settings(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://203.0.113.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://203.0.113.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert service_run(tmp_path, tmp_path / "run", fake.url) == 0
    assert len(fake.requests) == 6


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
    with open(out / "scores.csv", "w", newline="", encoding="utf-8-sig") as handle:  # a BOM, as Excel writes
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
    # Odd spacing, an unknown field and a broken tail: it cannot have been parsed and re-made.
    supplied = '{"time_to_first_audio_s":   0.41,\n "real_time_factor": 0.27, "peak_memory_mb": 1830,\n "note": "unfinished'
    (tmp_path / "alpha" / "metrics.json").write_text(supplied + "\n", encoding="utf-8")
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


def test_reveal_does_not_take_sources(tmp_path, capsys):
    hand_made_run(tmp_path, EXAMPLE)
    assert ab.main(["--reveal", str(tmp_path), "--source", "x=service:y"]) == 2
    assert ab.main(["--reveal"]) == 2
    assert capsys.readouterr().out == ""
