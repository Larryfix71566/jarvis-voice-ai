#!/usr/bin/env python3
"""Blind listening test for two or more text-to-speech sources (WS-44).

Design: docs/plans/MORTIMER_RELEASE_CLOSURE_PLAN.md 10.9 package 4, on top of
docs/plans/MORTIMER_LOCAL_VOICE_AND_MINI_PLAN.md Step 5d.

Generate a run: every source speaks every sentence. The clips are written to
--out under meaningless names (a1.wav, a2.wav, ...) with key.json (the answer),
sheet.csv (what to listen to, without the answer) and README.txt (how to
score). Nothing printed while generating says which clip is which.

    python3 scripts/tts_ab.py --out ~/tts_ab/run1 \\
        --source kokoro=service:bm_daniel \\
        --source designed=service:designed:jarvis \\
        --source pocket=folder:/path/to/pocket_wavs

Reveal a run, after scoring it:

    python3 scripts/tts_ab.py --reveal ~/tts_ab/run1

This script plays no audio, loads no model, and talks to nothing but the local
speech service. It uses only the standard library, so any Python 3.9 or later
runs it; the bot's virtualenv is not needed.
"""
from __future__ import annotations

import argparse
import csv
import http.client
import io
import ipaddress
import itertools
import json
import random
import re
import secrets
import shlex
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SERVICE_URL = "http://127.0.0.1:7863"
DEFAULT_TIMEOUT_S = 120.0
SERVICE_SAMPLE_RATE = 24000  # services/mortimer-speech: 16-bit mono PCM at 24 kHz
KEY_VERSION = 1
MIN_SCORE, MAX_SCORE = 1, 5

# Stand-in sentences in the four shapes Step 5d names: two short confirmations,
# two with numbers or times, two multi-clause explanations, two with proper
# nouns. The sentences saved for the bake-off live outside the repo; pass them
# with --sentences.
BUILTIN_SENTENCES = (
    "Done. The timer is set.",
    "Yes, I can do that.",
    "Your next meeting starts at 2:45 this afternoon and runs for ninety minutes.",
    "The total comes to 1,284 dollars and 37 cents, which is 12 percent less than last month.",
    "I checked the forecast for tomorrow, and although the morning looks clear, "
    "rain is likely after three, so you may want to move the walk earlier.",
    "The first search found nothing useful, so I tried a narrower one, "
    "and that turned up two articles worth reading.",
    "The flight from Chicago to Edinburgh connects through Reykjavik on Thursday.",
    "Beethoven finished his Ninth Symphony in Vienna, "
    "and Leonard Bernstein conducted it in Berlin in 1989.",
)

EPILOG = """\
sources (give --source at least twice; NAME is your label, letters, digits, . _ -):
  NAME=service:VOICE   the local speech service at --service-url; VOICE is an id
                       from its GET /voices, e.g. bm_daniel or designed:jarvis
  NAME=folder:PATH     a folder of WAV files made elsewhere, one per sentence,
                       matched to the sentences by file name order (digits
                       compare as numbers, so 2.wav comes before 10.wav). The
                       number of WAV files must equal the number of sentences.
                       The files are copied byte for byte: nothing is resampled
                       or made equally loud. If the folder holds a metrics.json
                       it is saved with the key when the run is generated, and
                       --reveal prints it as it is; nothing in it is computed.

scoring:
  Listen to the clips in the order sheet.csv gives. Write scores.csv in the
  output folder: a CSV file whose first line is the header
      file,score
  followed by one row per clip, for example
      a1.wav,4
  file is the clip's name; score is a number from 1 (worst) to 5 (best). Whole
  numbers are expected; 3.5 is accepted. Other columns are ignored, so a copy
  of sheet.csv with the score column filled in is a valid scores.csv.

--reveal DIR:
  Refuses until scores.csv has one valid score for every clip in the run. Then
  it prints each source's mean score and count, the winner of each sentence,
  the head-to-head count for every pair of sources, and any metrics.json.
  Tie rule: a sentence is won by the source with the highest score on it. If
  two or more sources share that highest score, the sentence is a tie between
  them and nobody wins it. In a head-to-head pair, equal scores on a sentence
  count as a tie for that pair. Ties are never broken.

A failed request to the speech service stops the run and removes the output
folder, so a partial run cannot be scored.
"""


class Refusal(Exception):
    """The run must not start or go on. The message is shown; the exit code is non-zero."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


class ServiceFailure(Exception):
    """One request to the speech service did not return usable audio."""


@dataclass(frozen=True)
class Source:
    name: str
    kind: str  # "service" or "folder"
    value: str  # a voice id, or a folder path


# ---------------------------------------------------------------- inputs

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def parse_source(spec: str) -> Source:
    name, eq, rest = spec.partition("=")
    kind, colon, value = rest.partition(":")
    name, kind, value = name.strip(), kind.strip().lower(), value.strip()
    if not eq or not colon or not value:
        raise Refusal(f"cannot read source {spec!r}; write NAME=service:VOICE or NAME=folder:PATH")
    if not _NAME_RE.match(name):
        raise Refusal(f"source name {name!r} may hold only letters, digits, '.', '_' and '-'")
    if kind not in ("service", "folder"):
        raise Refusal(f"source {name!r}: unknown kind {kind!r}; use service or folder")
    return Source(name=name, kind=kind, value=value)


def parse_sources(specs: list[str]) -> list[Source]:
    sources = [parse_source(s) for s in specs]
    if len(sources) < 2:
        raise Refusal(f"a blind test compares two or more sources; {len(sources)} given")
    names = [s.name for s in sources]
    repeated = sorted({n for n in names if names.count(n) > 1})
    if repeated:
        raise Refusal(f"source names must differ; repeated: {', '.join(repeated)}")
    return sources


def is_loopback_url(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_service_url(url: str, allow_remote: bool) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Refusal(f"--service-url {url!r} is not an http(s) URL")
    if not allow_remote and not is_loopback_url(url):
        raise Refusal(
            f"--service-url host {parts.hostname!r} is not this machine (127.0.0.1, ::1 or "
            "localhost). The sentences and voice data would leave the machine; pass "
            "--allow-remote if that is what you want.")


def load_sentences(path: str | None) -> list[str]:
    if path is None:
        return list(BUILTIN_SENTENCES)
    file = Path(path).expanduser()
    try:
        lines = file.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise Refusal(f"cannot read --sentences {str(file)!r}: {exc}") from None
    sentences = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    if not sentences:
        raise Refusal(f"--sentences {str(file)!r} holds no sentences")
    return sentences


def natural_key(name: str) -> tuple:
    """Sort key: file names in order, with runs of digits compared as numbers."""
    parts = re.split(r"(\d+)", name.lower())
    return tuple(int(p) if p.isdigit() else p for p in parts) + (name,)


def read_folder_source(source: Source, n_sentences: int) -> tuple[list[tuple[str, bytes]], str | None]:
    """Return ([(original file name, bytes)] in sentence order, metrics.json text or None)."""
    folder = Path(source.value).expanduser()
    if not folder.is_dir():
        raise Refusal(f"source {source.name!r}: {str(folder)!r} is not a folder")
    wavs = sorted(
        (p for p in folder.iterdir()
         if p.is_file() and p.suffix.lower() == ".wav" and not p.name.startswith(".")),
        key=lambda p: natural_key(p.name))
    if len(wavs) != n_sentences:
        raise Refusal(
            f"source {source.name!r}: the folder holds {len(wavs)} WAV files but there are "
            f"{n_sentences} sentences. It needs exactly one WAV per sentence.")
    clips: list[tuple[str, bytes]] = []
    for path in wavs:
        try:
            with wave.open(str(path), "rb") as reader:
                frames = reader.getnframes()
        except (wave.Error, EOFError, OSError) as exc:
            raise Refusal(
                f"source {source.name!r}: {path.name} is not a WAV file Python's wave module "
                f"can read ({exc}). Save it as plain PCM WAV.") from None
        if frames <= 0:
            raise Refusal(f"source {source.name!r}: {path.name} holds no audio")
        clips.append((path.name, path.read_bytes()))
    metrics_path = folder / "metrics.json"
    metrics = None
    if metrics_path.is_file():
        metrics = metrics_path.read_text(encoding="utf-8", errors="replace")
    return clips, metrics


# ---------------------------------------------------------------- service

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None  # a redirect becomes an HTTP error; the request never moves host


def build_opener() -> urllib.request.OpenerDirector:
    # No proxy (an http_proxy variable must not carry a loopback request away)
    # and no redirects.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _error_detail(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    try:
        body = json.loads(text)
        if isinstance(body, dict) and isinstance(body.get("error"), str):
            text = body["error"]
    except ValueError:
        pass
    return " ".join(text.split())[:200]


def synthesize(opener, base_url: str, voice: str, text: str, timeout: float) -> bytes:
    """POST /synthesize the way jarvis/bot/local_tts.py does; return raw PCM."""
    request = urllib.request.Request(
        base_url.rstrip("/") + "/synthesize",
        data=json.dumps({"text": text, "voice": voice}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    try:
        with opener.open(request, timeout=timeout) as response:
            status = response.getcode()
            rate = response.headers.get("X-Sample-Rate")
            pcm = response.read()
    except urllib.error.HTTPError as exc:
        try:
            detail = _error_detail(exc.read(2000))
        except Exception:  # noqa: BLE001 - the status alone is enough to stop
            detail = ""
        raise ServiceFailure(f"HTTP {exc.code}" + (f": {detail}" if detail else "")) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise ServiceFailure(f"no answer from the speech service ({reason})") from None
    if status != 200:
        raise ServiceFailure(f"HTTP {status}")
    if not pcm:
        raise ServiceFailure("the response held no audio")
    if rate is not None and rate.strip() != str(SERVICE_SAMPLE_RATE):
        raise ServiceFailure(
            f"the service reports {rate.strip()} Hz audio; this script wraps {SERVICE_SAMPLE_RATE} Hz only")
    if len(pcm) % 2:
        raise ServiceFailure("the audio stopped in the middle of a sample")
    return pcm


def pcm_to_wav(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(SERVICE_SAMPLE_RATE)
        writer.writeframes(pcm)
    return buffer.getvalue()


# ---------------------------------------------------------------- the shuffle

def plan_run(n_sentences: int, source_names: list[str], seed: int):
    """Decide every file name and the listening order from the seed alone.

    Returns (files, listening): files maps "aN.wav" to (sentence, source name),
    numbered across the whole run; listening is [(sentence, [file names])] with
    each sentence's files in their own shuffled order. Sentences count from 1.
    """
    rng = random.Random(seed)
    pairs = [(s, name) for s in range(1, n_sentences + 1) for name in source_names]
    rng.shuffle(pairs)
    files = {f"a{i}.wav": pair for i, pair in enumerate(pairs, start=1)}
    listening = []
    for sentence in range(1, n_sentences + 1):
        group = [file for file, (s, _) in files.items() if s == sentence]
        rng.shuffle(group)
        listening.append((sentence, group))
    return files, listening


def readme_text(n_sentences: int, n_sources: int, n_files: int, out: Path) -> str:
    reveal = f"python3 {shlex.quote(str(Path(__file__).resolve()))} --reveal {shlex.quote(str(out))}"
    return f"""\
Blind listening test (scripts/tts_ab.py)

This folder holds {n_files} clips: {n_sentences} sentences, each spoken once by each of {n_sources} sources.
The file names (a1.wav ...) say nothing about the sentence or the source.

1. Do NOT open key.json until every clip is scored. It is the answer.
2. Open sheet.csv. It lists, sentence by sentence, the clips to listen to.
   Play them in the order given.
3. Give every clip a score from {MIN_SCORE} (worst) to {MAX_SCORE} (best) for how natural and
   pleasant it sounds. Whole numbers are expected; 3.5 is accepted.
4. Write the scores to scores.csv in this folder. The first line is the header
       file,score
   and then one row per clip, for example
       a1.wav,4
   Other columns are ignored, so the simplest way is to copy sheet.csv to
   scores.csv and fill in its score column.
5. Then run:
       {reveal}
   It refuses until all {n_files} clips have a valid score.

What the reveal reports: each source's mean score, the winner of each
sentence, and a head-to-head count for every pair of sources. A sentence is
won by the source with the highest score on it. If two or more sources share
that highest score the sentence is a tie between them and nobody wins it.
Ties are never broken.

About the audio: clips that came from a folder are byte-for-byte copies of the
files supplied. Nothing was resampled or made equally loud, so a difference in
loudness or quality is a real difference between sources and yours to notice.
Clips from the speech service are its own audio saved as 24 kHz mono 16-bit
WAV. Judge by ear only: file sizes and file properties can differ by source.
"""


# ---------------------------------------------------------------- generate

def generate(args) -> int:
    if not args.out:
        raise Refusal("--out DIR is required (or --reveal DIR to score a finished run)")
    sources = parse_sources(args.source or [])
    check_service_url(args.service_url, args.allow_remote)
    if args.timeout <= 0:
        raise Refusal("--timeout must be more than 0 seconds")
    out = Path(args.out).expanduser()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Refusal(
            f"{str(out)!r} already exists and is not an empty folder. A previous run is never "
            "overwritten; choose a new --out.")
    sentences = load_sentences(args.sentences)
    seed = args.seed if args.seed is not None else secrets.randbits(63)
    names = [s.name for s in sources]
    files, listening = plan_run(len(sentences), names, seed)

    # Folder sources first: they need no network, and a wrong count stops the
    # run before the speech service is asked for anything.
    clips: dict[tuple[int, str], bytes] = {}
    origins: dict[tuple[int, str], str] = {}
    metrics: dict[str, str | None] = {}
    for source in sources:
        if source.kind != "folder":
            continue
        folder_clips, metrics[source.name] = read_folder_source(source, len(sentences))
        for index, (origin, data) in enumerate(folder_clips, start=1):
            clips[(index, source.name)] = data
            origins[(index, source.name)] = origin

    total = len(files)
    print(f"Sources: {len(sources)}. Sentences: {len(sentences)}. Clips: {total}.")
    wanted = sum(1 for s in sources if s.kind == "service") * len(sentences)
    try:
        opener = build_opener()
        done = 0
        for source in sources:
            if source.kind != "service":
                continue
            for index, text in enumerate(sentences, start=1):
                try:
                    pcm = synthesize(opener, args.service_url, source.value, text, args.timeout)
                except ServiceFailure as exc:
                    raise Refusal(
                        f"source {source.name!r} failed on sentence {index}: {exc}. "
                        f"The run is stopped and nothing is kept; {str(out)!r} does not exist.",
                        code=1) from None
                clips[(index, source.name)] = pcm_to_wav(pcm)
                done += 1
                print(f"Speech service: {done} of {wanted} clips received.", file=sys.stderr)

        out.mkdir(parents=True, exist_ok=True)
        for file, pair in files.items():
            (out / file).write_bytes(clips[pair])
        with open(out / "sheet.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["sentence", "text", "file", "score"])
            for sentence, group in listening:
                for file in group:
                    writer.writerow([sentence, sentences[sentence - 1], file, ""])
        (out / "README.txt").write_text(
            readme_text(len(sentences), len(sources), total, out.resolve()), encoding="utf-8")
        key = {
            "version": KEY_VERSION,
            "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "seed": seed,
            "sentences": sentences,
            "sources": [_source_record(s, args.service_url, metrics) for s in sources],
            "files": {
                file: _file_record(pair, origins) for file, pair in files.items()
            },
        }
        # key.json goes last: a folder without it is not a run and cannot be revealed.
        (out / "key.json").write_text(json.dumps(key, indent=2) + "\n", encoding="utf-8")
    except BaseException:
        # `out` was absent or empty when the run began, so removing it loses nothing.
        shutil.rmtree(out, ignore_errors=True)
        raise

    print(f"Wrote {total} clips, sheet.csv, README.txt and key.json to {out}")
    print("Score the clips as README.txt says. Do not open key.json before scores.csv is complete.")
    return 0


def _source_record(source: Source, service_url: str, metrics: dict) -> dict:
    if source.kind == "service":
        return {"name": source.name, "kind": "service", "voice": source.value,
                "service_url": service_url}
    return {"name": source.name, "kind": "folder",
            "path": str(Path(source.value).expanduser().resolve()),
            "metrics_json": metrics.get(source.name)}


def _file_record(pair: tuple[int, str], origins: dict) -> dict:
    record = {"sentence": pair[0], "source": pair[1]}
    if pair in origins:
        record["original_file"] = origins[pair]
    return record


# ---------------------------------------------------------------- reveal

_SCORE_RE = re.compile(r"^[1-5](\.\d+)?$")


def parse_score(text: str) -> float | None:
    text = text.strip()
    if not _SCORE_RE.match(text):
        return None
    value = float(text)
    return value if MIN_SCORE <= value <= MAX_SCORE else None


def _join(files) -> str:
    return ", ".join(sorted(files, key=natural_key))


def load_key(folder: Path) -> dict:
    path = folder / "key.json"
    if not path.is_file():
        raise Refusal(f"{str(folder)!r} holds no key.json; it is not a finished tts_ab run")
    try:
        key = json.loads(path.read_text(encoding="utf-8"))
        if key["version"] != KEY_VERSION:
            raise Refusal(f"key.json version {key['version']!r} is not one this script reads")
        names = [s["name"] for s in key["sources"]]
        n_sentences = len(key["sentences"])
        seen = set()
        for file, record in key["files"].items():
            pair = (record["sentence"], record["source"])
            if (not isinstance(file, str) or record["source"] not in names or pair in seen
                    or not isinstance(record["sentence"], int)
                    or not 1 <= record["sentence"] <= n_sentences):
                raise ValueError("bad file record")
            seen.add(pair)
        if len(names) < 2 or len(set(names)) != len(names) or len(seen) != n_sentences * len(names):
            raise ValueError("incomplete")
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Refusal("key.json is damaged or incomplete; this run cannot be revealed") from None
    return key


def read_scores(folder: Path, key_files) -> dict[str, float]:
    """Return {file: score} for exactly the files in the key, or refuse.

    The refusal names files only. It never says what a file is.
    """
    path = folder / "scores.csv"
    if not path.is_file():
        raise Refusal(
            f"no scores.csv in {str(folder)!r}. Score every clip first (see README.txt); "
            "nothing is revealed before that.")
    with open(path, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    header = [cell.strip().lower() for cell in rows[0]] if rows else []
    if "file" not in header or "score" not in header:
        raise Refusal(
            "scores.csv must start with a header line that has the columns file and score "
            "(file,score). Nothing is revealed.")
    file_col, score_col = header.index("file"), header.index("score")
    known = set(key_files)
    scores: dict[str, float] = {}
    invalid: dict[str, str] = {}
    repeated: set[str] = set()
    unknown: set[str] = set()
    seen: set[str] = set()
    for row in rows[1:]:
        if not any(cell.strip() for cell in row):
            continue
        name = row[file_col].strip().lower() if len(row) > file_col else ""
        raw = row[score_col].strip() if len(row) > score_col else ""
        if name and not name.endswith(".wav"):
            name += ".wav"
        if name not in known:
            unknown.add(name or "(blank file name)")
            continue
        if name in seen:
            repeated.add(name)
            continue
        seen.add(name)
        if not raw:
            continue  # an unfilled row: counted as not scored yet
        value = parse_score(raw)
        if value is None:
            invalid[name] = raw
        else:
            scores[name] = value
    for name in repeated:
        scores.pop(name, None)
        invalid.pop(name, None)
    missing = known - set(scores) - set(invalid) - repeated
    problems = []
    if missing:
        problems.append(f"  no score yet ({len(missing)}): {_join(missing)}")
    if invalid:
        shown = ", ".join(f"{f} ({invalid[f]!r})" for f in sorted(invalid, key=natural_key))
        problems.append(
            f"  not a number from {MIN_SCORE} to {MAX_SCORE} ({len(invalid)}): {shown}")
    if repeated:
        problems.append(f"  listed more than once ({len(repeated)}): {_join(repeated)}")
    if unknown:
        problems.append(f"  not a clip in this run ({len(unknown)}): {_join(unknown)}")
    if problems:
        raise Refusal(
            "scores.csv is not complete, so nothing is revealed.\n" + "\n".join(problems))
    return scores


def summarize(key: dict, scores: dict[str, float]) -> dict:
    """All the reveal arithmetic. No tie is broken anywhere.

    means:    {source: (mean score, count)}
    table:    {sentence: {source: (file, score)}}
    winners:  {sentence: [sources sharing the highest score]}; one name is an
              outright win, more than one is a tie between those names
    outright: {source: sentences won outright}
    tied_sentences: how many sentences had no outright winner
    head_to_head: {(a, b): (a wins, b wins, ties)} for every pair, in key order
    """
    names = [s["name"] for s in key["sources"]]
    table: dict[int, dict[str, tuple[str, float]]] = {}
    for file, record in key["files"].items():
        table.setdefault(record["sentence"], {})[record["source"]] = (file, scores[file])
    means = {}
    for name in names:
        values = [row[name][1] for row in table.values()]
        means[name] = (sum(values) / len(values), len(values))
    winners = {}
    for sentence in sorted(table):
        best = max(score for _, score in table[sentence].values())
        winners[sentence] = [n for n in names if table[sentence][n][1] == best]
    outright = {n: sum(1 for w in winners.values() if w == [n]) for n in names}
    head_to_head = {}
    for a, b in itertools.combinations(names, 2):
        a_wins = sum(1 for row in table.values() if row[a][1] > row[b][1])
        b_wins = sum(1 for row in table.values() if row[b][1] > row[a][1])
        head_to_head[(a, b)] = (a_wins, b_wins, len(table) - a_wins - b_wins)
    return {
        "means": means, "table": table, "winners": winners, "outright": outright,
        "tied_sentences": sum(1 for w in winners.values() if len(w) > 1),
        "head_to_head": head_to_head,
    }


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def format_results(key: dict, result: dict) -> str:
    names = [s["name"] for s in key["sources"]]
    width = max(len(n) for n in names + ["source"])
    lines = [
        f"Blind test revealed: {_plural(len(key['sentences']), 'sentence')}, "
        f"{_plural(len(names), 'source')}, {_plural(len(key['files']), 'clip')}, "
        f"seed {key['seed']}.",
        "",
        "Mean score by source",
        f"  {'source'.ljust(width)}  mean   clips",
    ]
    for name in names:
        mean, count = result["means"][name]
        lines.append(f"  {name.ljust(width)}  {mean:.3f}  {count}")
    lines += ["", "Winner of each sentence (highest score; an equal highest score is a tie, "
                  "and nobody wins it)"]
    for sentence, top in result["winners"].items():
        row = result["table"][sentence]
        verdict = top[0] if len(top) == 1 else "tie: " + ", ".join(top)
        detail = ", ".join(f"{n} {row[n][1]:g} ({row[n][0]})" for n in names)
        lines.append(f"  {sentence}. {verdict}  [{detail}]")
    won = ", ".join(f"{n} {result['outright'][n]}" for n in names)
    lines.append(f"  Sentences won outright: {won}. Tied sentences: {result['tied_sentences']}.")
    lines += ["", "Head to head, sentence by sentence"]
    for (a, b), (a_wins, b_wins, ties) in result["head_to_head"].items():
        lines.append(f"  {a} vs {b}: {a} {a_wins}, {b} {b_wins}, ties {ties}")
    folders = [s for s in key["sources"] if s.get("kind") == "folder"]
    if folders:
        lines += ["", "metrics.json of folder sources (as supplied when the run was generated; "
                      "nothing here is computed by this script)"]
        for source in folders:
            text = source.get("metrics_json")
            if text is None:
                lines.append(f"  {source['name']}: no metrics.json")
            else:
                lines.append(f"  {source['name']}:")
                lines.append(text.rstrip("\n"))
    return "\n".join(lines)


def reveal(args) -> int:
    target = args.reveal or args.out
    if not target:
        raise Refusal("--reveal needs the run's folder: --reveal DIR")
    if args.reveal and args.out and Path(args.reveal) != Path(args.out):
        raise Refusal("--reveal DIR and --out name different folders; give one")
    if args.source:
        raise Refusal("--reveal reads a finished run; it takes no --source")
    folder = Path(target).expanduser()
    key = load_key(folder)
    scores = read_scores(folder, key["files"].keys())
    print(format_results(key, summarize(key, scores)))
    return 0


# ---------------------------------------------------------------- command line

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tts_ab.py",
        description="Blind listening test for two or more text-to-speech sources: "
                    "write shuffled clips to score, then reveal the result.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", metavar="DIR",
                        help="folder for a new run; it must not exist, or must be empty")
    parser.add_argument("--source", action="append", metavar="NAME=KIND:VALUE",
                        help="a source to compare; give it two or more times (see below)")
    parser.add_argument("--sentences", metavar="FILE",
                        help="one sentence per line; blank lines and lines starting with # are "
                             f"skipped (default: {len(BUILTIN_SENTENCES)} built-in sentences)")
    parser.add_argument("--seed", type=int, metavar="N",
                        help="seed for the shuffle (default: a fresh random one, saved in key.json)")
    parser.add_argument("--service-url", default=DEFAULT_SERVICE_URL, metavar="URL",
                        help=f"the local speech service (default: {DEFAULT_SERVICE_URL})")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, metavar="SECONDS",
                        help=f"time allowed for each request to the service (default: {DEFAULT_TIMEOUT_S:g})")
    parser.add_argument("--allow-remote", action="store_true",
                        help="let --service-url name a host other than this machine")
    parser.add_argument("--reveal", nargs="?", const="", metavar="DIR",
                        help="print the result of the scored run in DIR; refuses until "
                             "scores.csv covers every clip")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.reveal is not None:
            return reveal(args)
        return generate(args)
    except Refusal as exc:
        print(f"tts_ab: {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
