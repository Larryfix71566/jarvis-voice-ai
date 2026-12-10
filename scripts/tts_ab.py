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

A run is built in a private folder beside --out and moved into place only when
it is complete. An existing empty --out is replaced by the finished run. A
failed or interrupted run leaves nothing behind and leaves an existing empty
--out as it is.

This script plays no audio, loads no model, and talks to nothing but the local
speech service. It uses only the standard library, so any Python 3.9 or later
runs it; the bot's virtualenv is not needed.
"""
from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import http.client
import io
import ipaddress
import itertools
import json
import os
import random
import re
import secrets
import shlex
import shutil
import signal
import socket
import struct
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SERVICE_URL = "http://127.0.0.1:7863"
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_MAX_SECONDS = 600.0
DEFAULT_WARM_SECONDS = 120.0
WARM_POLL_S = 2.0            # pause between retries while a voice is loading
WARM_REQUEST_TIMEOUT_S = 10.0
SERVICE_SAMPLE_RATE = 24000  # services/mortimer-speech: 16-bit mono PCM at 24 kHz
# What services/mortimer-speech sends on a good /synthesize (its StreamResponse
# headers). Its errors are application/json.
SERVICE_CONTENT_TYPE = "application/octet-stream"
# The service answers 503 with {"state": ...} while a designed voice is not
# ready. These states pass on their own; anything else is a real failure.
LOADING_STATES = ("loading", "cold", "busy")
STAGING_PREFIX = ".tts_ab-"
MAX_LIMIT_S = 86400.0         # no time limit may be longer than a day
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
                       from its GET /voices, e.g. bm_daniel or designed:jarvis.
                       Each voice is warmed first (POST /warm); while the
                       service answers 503 because a voice is still loading,
                       the request is retried for up to --warm-seconds.
  NAME=folder:PATH     a folder of WAV files made elsewhere, one per sentence,
                       matched to the sentences by file name order (digits
                       compare as numbers, so 2.wav comes before 10.wav). The
                       number of WAV files must equal the number of sentences.
                       Accepted: PCM WAV (plain, or WAVE_FORMAT_EXTENSIBLE with
                       a PCM sub-format), the same on every Python version.
                       Floating-point, compressed, RF64 and RIFX files are
                       refused before the run: convert them to 16- or 24-bit PCM.
                       Each clip keeps its samples bit for bit; nothing is
                       resampled or made equally loud. Only the file's wrapper
                       is rewritten, without tags (title, artist, encoder and
                       so on), so that a player cannot show where a clip came
                       from. key.json records a SHA-256 of each original file
                       and of its audio, and --reveal checks the clips again.
                       If the folder holds a metrics.json (UTF-8 JSON) its text
                       is saved with the key when the run is generated, and
                       --reveal prints it as it is; nothing in it is computed.

the output folder:
  --out must not exist, or must be an empty real folder; a symbolic link is
  refused, the folder above it must already exist and be writable, and --out
  may not be the folder you are in or one above it (name a folder you are not
  standing in). The run is built in a private folder beside --out and moved
  into place only when it is complete. An existing empty --out is replaced by
  the finished run: the empty folder is removed and the run takes its name and
  permissions. If --out stops being empty in the meantime, the run is discarded
  and --out is left as it is. A failed or interrupted run (Ctrl-C, a closed
  terminal window, a kill) removes only its own private folder and leaves an
  existing empty --out as it is.

time limits, for each request to the speech service:
  --timeout       the longest silence allowed: while connecting, while waiting
                  for the first audio, and between two pieces of audio. It is
                  not a limit on the whole request.
  --max-seconds   the longest the whole request may take, checked each time
                  audio arrives.
  --warm-seconds  how long to keep retrying while a voice is still loading.

scoring:
  Listen to the clips in the order sheet.csv gives. Write scores.csv in the
  output folder: a CSV file whose first line is the header
      file,score
  (filename,score is read too) followed by one row per clip, for example
      a1.wav,4
  file is the clip's name; score is a number from 1 (worst) to 5 (best). Whole
  numbers are expected; 3.5 is accepted. Other columns are ignored, so a copy
  of sheet.csv with the score column filled in is a valid scores.csv. Save it
  as "CSV UTF-8"; UTF-16 is read only when the file starts with its byte order
  mark, and any other encoding is refused.

--reveal DIR:
  Refuses until scores.csv has one valid score for every clip in the run. Then
  it prints each source's mean score and count, the winner of each sentence,
  the head-to-head count for every pair of sources, and any metrics.json.
  Tie rule: a sentence is won by the source with the highest score on it. If
  two or more sources share that highest score, the sentence is a tie between
  them and nobody wins it. In a head-to-head pair, equal scores on a sentence
  count as a tie for that pair. Ties are never broken.
  It then checks each clip that came from a folder against the audio hash in
  key.json. If a clip is missing or its audio has changed, the results are
  still printed and --reveal exits 1.
"""


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_STOP_SIGNALS = tuple(s for s in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None))
                      if s is not None)


class Refusal(Exception):
    """The run must not start or go on. The message is shown; the exit code is non-zero."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


class ServiceFailure(Exception):
    """One request to the speech service did not return usable audio."""

    def __init__(self, message: str, loading: bool = False):
        # Server text never breaks the line and never drives the terminal:
        # whitespace is collapsed and control characters are shown escaped.
        super().__init__(_CONTROL_RE.sub(lambda m: f"\\x{ord(m.group()):02x}",
                                         " ".join(message.split())))
        self.loading = loading  # a 503 that says the voice is still loading


class Signalled(BaseException):
    """SIGTERM or SIGHUP arrived. Raised so that clean-up runs as it does for Ctrl-C."""

    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


class WavProblem(Exception):
    """A WAV file this script will not use. The message completes '<file> ...'."""


@dataclass(frozen=True)
class Source:
    name: str
    kind: str  # "service" or "folder"
    value: str  # a voice id, or a folder path


@dataclass(frozen=True)
class WavAudio:
    fmt: bytes   # a canonical fmt chunk: 16 bytes for PCM, 40 for extensible PCM
    data: bytes  # the data chunk, verbatim
    channels: int
    rate: int
    bits: int
    frames: int


@dataclass(frozen=True)
class FolderClip:
    name: str             # the original file name
    wav: bytes            # the clip as it will be written: RIFF/WAVE, fmt, data
    original_sha256: str  # of the file as supplied
    audio_sha256: str     # of its data chunk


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


def _split_service_url(url: str):
    """Return (scheme, host, has_userinfo), or None when the URL cannot be read."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 - reading it validates the port
        userinfo = parts.username is not None or parts.password is not None or "@" in parts.netloc
    except ValueError:
        return None
    return parts.scheme, host, userinfo, ("?" in url or "#" in url)


def is_loopback_url(url: str) -> bool:
    split = _split_service_url(url)
    if split is None:
        return False
    scheme, host = split[0], split[1]
    if scheme not in ("http", "https") or not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_service_url(url: str, allow_remote: bool) -> None:
    split = _split_service_url(url)
    if split is None or split[0] not in ("http", "https") or not split[1]:
        raise Refusal("--service-url is not a usable http(s) URL; write it like "
                      f"{DEFAULT_SERVICE_URL}")
    if split[2]:
        raise Refusal("--service-url must not carry a user name or password")
    if split[3]:
        raise Refusal("--service-url must not carry a query (?) or a fragment (#)")
    if not allow_remote and not is_loopback_url(url):
        raise Refusal(
            f"--service-url host {split[1]!r} is not this machine (127.0.0.1, ::1 or "
            "localhost). The sentences and voice data would leave the machine; pass "
            "--allow-remote if that is what you want.")


def load_sentences(path: str | None) -> tuple[list[str], int]:
    """Return (sentences, number of comment lines skipped)."""
    if path is None:
        return list(BUILTIN_SENTENCES), 0
    file = Path(path).expanduser()
    try:
        lines = file.read_bytes().decode("utf-8-sig").splitlines()
    except OSError as exc:
        raise Refusal(f"cannot read --sentences {str(file)!r}: {exc}") from None
    except UnicodeDecodeError:
        raise Refusal(f"--sentences {str(file)!r} is not UTF-8 text; save it as UTF-8") from None
    stripped = [ln.strip() for ln in lines]
    sentences = [ln for ln in stripped if ln and not ln.startswith("#")]
    skipped = sum(1 for ln in stripped if ln.startswith("#"))
    if not sentences:
        raise Refusal(f"--sentences {str(file)!r} holds no sentences")
    return sentences, skipped


def natural_key(name: str) -> tuple:
    """Sort key for file names: runs of ASCII digits compare as numbers.

    Every part is a tagged tuple, so any two names can be compared.
    """
    parts = re.split(r"([0-9]+)", name.lower())
    key = [(0, int(p), "") if i % 2 else (1, 0, p) for i, p in enumerate(parts)]
    return tuple(key) + ((-1, 0, name),)


# ---------------------------------------------------------------- WAV files

_PCM_GUID_TAIL = bytes.fromhex("000000001000800000aa00389b71")  # KSDATAFORMAT_SUBTYPE_*, after the code
_CONVERT = "Convert it to 16- or 24-bit PCM WAV."


def parse_wav(raw: bytes) -> WavAudio:
    """Read the RIFF container ourselves, so that what is accepted is the same
    on every Python version and nothing but fmt and data is carried over."""
    magic = raw[:4]
    if magic in (b"RF64", b"BW64"):
        raise WavProblem(f"is an {magic.decode()} (64-bit) file, which this script does not "
                         f"read. {_CONVERT}")
    if magic == b"RIFX":
        raise WavProblem(f"is a big-endian RIFX file, which this script does not read. {_CONVERT}")
    if len(raw) < 12 or magic != b"RIFF" or raw[8:12] != b"WAVE":
        raise WavProblem("is not a WAV file")
    riff_size = struct.unpack("<I", raw[4:8])[0]
    end = min(len(raw), 8 + riff_size) if riff_size >= 4 else len(raw)
    fmt = data = None
    pos = 12
    while pos + 8 <= end:
        tag = raw[pos:pos + 4]
        size = struct.unpack("<I", raw[pos + 4:pos + 8])[0]
        start = pos + 8
        if start + size > len(raw):
            label = ascii(tag.decode("latin-1"))  # unprintable bytes are shown escaped
            raise WavProblem(f"is truncated: its {label} chunk says {size} bytes but only "
                             f"{len(raw) - start} are in the file. Export it again.")
        if tag == b"fmt ":
            if fmt is not None:
                raise WavProblem("has more than one fmt chunk")
            fmt = raw[start:start + size]
        elif tag == b"data":
            if data is not None:
                raise WavProblem("has more than one data chunk")
            data = raw[start:start + size]
        pos = start + size + (size & 1)  # chunks are padded to an even length
    if fmt is None:
        raise WavProblem("has no fmt chunk, so it is not a usable WAV file")
    if data is None:
        raise WavProblem("has no data chunk, so it holds no audio")
    if len(fmt) < 16:
        raise WavProblem("has a fmt chunk too short to read")
    code, channels, rate, _, align, bits = struct.unpack("<HHIIHH", fmt[:16])
    if code == 0xFFFE:  # WAVE_FORMAT_EXTENSIBLE: the real format is in the sub-format
        if len(fmt) < 40:
            raise WavProblem("has a fmt chunk too short to read")
        if fmt[26:40] != _PCM_GUID_TAIL:
            raise WavProblem(f"holds compressed or unknown audio (an unrecognised sub-format). {_CONVERT}")
        code = struct.unpack("<H", fmt[24:26])[0]
        extensible = fmt[18:24]  # valid bits and channel mask
    else:
        extensible = None
    if code == 3:
        raise WavProblem(f"holds floating-point samples. {_CONVERT}")
    if code != 1:
        raise WavProblem(f"holds compressed or unknown audio (format tag 0x{code:04X}). {_CONVERT}")
    if channels < 1 or rate < 1 or bits not in (8, 16, 24, 32) or align != channels * bits // 8:
        raise WavProblem("has a header whose channels, bit depth and block size do not agree")
    frames = len(data) // align
    if frames < 1:
        raise WavProblem("holds no audio")
    # The fmt chunk is written afresh from the fields read, so that no byte
    # beyond the standard fields reaches a clip. The fields themselves are
    # carried over as read (valid bits and channel mask included); they are
    # not checked beyond the tests above. The byte rate is recomputed.
    if extensible is None:
        clean = struct.pack("<HHIIHH", 1, channels, rate, rate * align, align, bits)
    else:
        clean = (struct.pack("<HHIIHH", 0xFFFE, channels, rate, rate * align, align, bits)
                 + struct.pack("<H", 22) + extensible + struct.pack("<H", 1) + _PCM_GUID_TAIL)
    return WavAudio(fmt=clean, data=data, channels=channels, rate=rate, bits=bits, frames=frames)


def _chunk(tag: bytes, body: bytes) -> bytes:
    return tag + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) % 2 else b"")


def build_wav(fmt: bytes, data: bytes) -> bytes:
    """A WAV file holding only RIFF/WAVE, fmt and data: no tags of any kind."""
    body = b"WAVE" + _chunk(b"fmt ", fmt) + _chunk(b"data", data)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def read_folder_source(source: Source, n_sentences: int) -> tuple[list[FolderClip], str | None]:
    """Return (clips in sentence order, metrics.json text or None)."""
    folder = Path(source.value).expanduser()
    try:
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
        clips: list[FolderClip] = []
        for path in wavs:
            raw = path.read_bytes()
            try:
                audio = parse_wav(raw)
            except WavProblem as problem:
                raise Refusal(f"source {source.name!r}: {path.name} {problem}") from None
            clips.append(FolderClip(
                name=path.name, wav=build_wav(audio.fmt, audio.data),
                original_sha256=hashlib.sha256(raw).hexdigest(),
                audio_sha256=hashlib.sha256(audio.data).hexdigest()))
        metrics_path = folder / "metrics.json"
        metrics = None
        if metrics_path.is_file():
            metrics = _read_metrics(source, folder, metrics_path.read_bytes())
    except OSError as exc:
        raise Refusal(f"source {source.name!r}: cannot read {str(folder)!r}: {exc}") from None
    return clips, metrics


def _read_metrics(source: Source, folder: Path, raw: bytes) -> str:
    """The file's text as it is. It is checked to be UTF-8 JSON, never re-made."""
    where = f"source {source.name!r}: metrics.json in {str(folder)!r}"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal(f"{where} is not UTF-8 text; save it as UTF-8 or remove it") from None
    try:
        json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise Refusal(f"{where} is not valid JSON ({exc}); fix it or remove it") from None
    return text


# ---------------------------------------------------------------- service

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None  # a redirect becomes an HTTP error; the request never moves host


def build_opener() -> urllib.request.OpenerDirector:
    # No proxy (an http_proxy variable must not carry a loopback request away)
    # and no redirects.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _json_request(base_url: str, route: str, body: dict) -> urllib.request.Request:
    return urllib.request.Request(
        base_url.rstrip("/") + route,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")


def _error_body(raw: bytes) -> tuple[str, object]:
    """Return (a short one-line detail, the body's "state" if it has one)."""
    text = raw.decode("utf-8", errors="replace")
    state = None
    try:
        body = json.loads(text)
        if isinstance(body, dict):
            state = body.get("state")
            if isinstance(body.get("error"), str):
                text = body["error"]
    except ValueError:
        pass
    return " ".join(text.split())[:200], state


def warm_voice(opener, base_url: str, voice: str, timeout: float) -> None:
    """Ask the service to start loading a voice (POST /warm {"voice"}), as the
    bot does. Best effort: every error is ignored, the run finds out anyway."""
    try:
        request = _json_request(base_url, "/warm", {"voice": voice})
        with opener.open(request, timeout=min(timeout, WARM_REQUEST_TIMEOUT_S)) as response:
            response.read()
    except Exception:  # noqa: BLE001 - warm-up never stops a run
        pass


def failed_state(opener, base_url: str, voice: str, timeout: float) -> str | None:
    """One GET /health: the voice's state if the service says it failed to load.
    Best effort; any trouble means no extra detail."""
    try:
        request = urllib.request.Request(base_url.rstrip("/") + "/health", method="GET")
        with opener.open(request, timeout=min(timeout, WARM_REQUEST_TIMEOUT_S)) as response:
            state = json.loads(response.read(200000).decode("utf-8"))["designed"][voice]
    except Exception:  # noqa: BLE001
        return None
    if isinstance(state, str) and state.startswith("failed"):
        return " ".join(state.split())[:200]
    return None


def _is_timeout(exc: BaseException) -> bool:
    return isinstance(exc, socket.timeout) or isinstance(getattr(exc, "reason", None), socket.timeout)


def synthesize(opener, base_url: str, voice: str, text: str, timeout: float,
               max_seconds: float = DEFAULT_MAX_SECONDS) -> bytes:
    """POST /synthesize the way jarvis/bot/local_tts.py does; return raw PCM.

    `timeout` is an idle limit (each connect or read); `max_seconds` bounds the
    whole request and is checked every time a piece of audio arrives.
    """
    request = _json_request(base_url, "/synthesize", {"text": text, "voice": voice})
    started = time.monotonic()
    pieces: list[bytes] = []
    answered = False
    try:
        with opener.open(request, timeout=timeout) as response:
            answered = True
            status = response.getcode()
            rate = response.headers.get("X-Sample-Rate")
            content_type = response.headers.get("Content-Type")
            declared = response.headers.get("Content-Length")
            while True:
                piece = response.read1(65536)
                if not piece:
                    break
                pieces.append(piece)
                if time.monotonic() - started > max_seconds:
                    raise ServiceFailure(
                        f"the request took longer than {max_seconds:g} s (--max-seconds)")
    except ServiceFailure:
        raise
    except urllib.error.HTTPError as exc:
        try:
            detail, state = _error_body(exc.read(4000))
        except Exception:  # noqa: BLE001 - the status alone is enough to stop
            detail, state = "", None
        raise ServiceFailure(
            f"HTTP {exc.code}" + (f": {detail}" if detail else ""),
            loading=exc.code == 503 and state in LOADING_STATES) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        if _is_timeout(exc):
            raise ServiceFailure(
                f"the speech service sent nothing for {timeout:g} s (--timeout)") from None
        if answered:
            raise ServiceFailure(
                "the audio was truncated: the connection closed before the response ended") from None
        reason = getattr(exc, "reason", None) or exc
        raise ServiceFailure(f"no answer from the speech service ({reason})") from None
    pcm = b"".join(pieces)
    if status != 200:
        raise ServiceFailure(f"HTTP {status}")
    if declared is not None and declared.strip().isdigit() and int(declared) != len(pcm):
        raise ServiceFailure(
            f"the audio was truncated: {len(pcm)} of {int(declared)} bytes arrived")
    if content_type is not None:
        media = content_type.split(";")[0].strip().lower()
        if media != SERVICE_CONTENT_TYPE:
            raise ServiceFailure(
                f"the response is {media or 'unlabelled'}, not audio (the service sends "
                f"{SERVICE_CONTENT_TYPE})")
    if not pcm:
        raise ServiceFailure("the response held no audio")
    if rate is not None and rate.strip() != str(SERVICE_SAMPLE_RATE):
        raise ServiceFailure(
            f"the service reports {rate.strip()} Hz audio; this script wraps {SERVICE_SAMPLE_RATE} Hz only")
    if len(pcm) % 2:
        raise ServiceFailure("the audio stopped in the middle of a sample")
    return pcm


def synthesize_when_ready(opener, base_url: str, voice: str, text: str, timeout: float,
                          max_seconds: float, warm_seconds: float, on_wait=None) -> bytes:
    """synthesize(), retried while the service says the voice is still loading.

    The service starts a failed load again on every /synthesize and then reads
    `loading`, so the reason for a failure shows on /health only between two
    requests. It is asked there before each retry and the last reason seen is
    put in the final error.
    """
    waiting_since = None
    last_failed = None
    while True:
        try:
            return synthesize(opener, base_url, voice, text, timeout, max_seconds)
        except ServiceFailure as exc:
            if not exc.loading:
                raise
            now = time.monotonic()
            if waiting_since is None:
                waiting_since = now
                if on_wait is not None and warm_seconds > 0:
                    on_wait()
            left = warm_seconds - (now - waiting_since)
            if left <= 0:
                why = (f"; the service reported the voice as {last_failed!r}"
                       if last_failed else "")
                raise ServiceFailure(
                    f"{exc}; still not ready after {warm_seconds:g} s (--warm-seconds){why}") from None
            time.sleep(min(WARM_POLL_S, left))
            last_failed = failed_state(opener, base_url, voice, timeout) or last_failed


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
   scores.csv and fill in its score column. Save it as "CSV UTF-8".
5. Then run:
       {reveal}
   It refuses until all {n_files} clips have a valid score.

What the reveal reports: each source's mean score, the winner of each
sentence, and a head-to-head count for every pair of sources. A sentence is
won by the source with the highest score on it. If two or more sources share
that highest score the sentence is a tie between them and nobody wins it.
Ties are never broken.

About the audio: in a clip that came from a folder, the samples are bit for
bit those of the file supplied. Nothing was resampled, converted or made
equally loud. Only the file's wrapper was written afresh: whatever tags the
file carried (title, artist, encoder, comments and the like) were left out, so
that a player cannot show where a clip came from. key.json records a SHA-256
of each original file and of its audio, and the reveal checks the clips
against them. Sample rate, bit depth, number of channels and loudness can
still differ from one source to another; such a difference is real and yours
to notice. Clips from the speech service are its own audio saved as 24 kHz
mono 16-bit WAV. Judge by ear only: file sizes can differ by source.
"""


# ---------------------------------------------------------------- generate

def check_out(arg: str) -> Path:
    """--out as given must be absent, or an empty real folder, with a parent that exists."""
    out = Path(os.path.abspath(os.path.expanduser(arg)))
    if os.path.islink(out):
        raise Refusal(f"--out {str(out)!r} is a symbolic link. Give the real folder, or a new name.")
    # An existing empty --out is removed and replaced by the run. Doing that to
    # the folder the shell is in (or one above it) would leave the shell in a
    # folder that no longer exists.
    try:
        here, real = os.path.realpath(os.getcwd()), os.path.realpath(out)
    except OSError:
        here = real = None
    if here is not None and (here == real or here.startswith(real.rstrip(os.sep) + os.sep)):
        raise Refusal(f"--out {str(out)!r} is the folder you are in, or one above it. "
                      "Name a folder you are not standing in.")
    try:
        if os.path.lexists(out):
            if not out.is_dir() or any(out.iterdir()):
                raise Refusal(
                    f"{str(out)!r} already exists and is not an empty folder. A previous run is "
                    "never overwritten; choose a new --out.")
        elif not out.parent.is_dir():
            raise Refusal(f"the folder that would hold --out, {str(out.parent)!r}, does not "
                          "exist. Create it first.")
    except OSError as exc:
        raise Refusal(f"cannot use --out {str(out)!r}: {exc}") from None
    return out


class _signals_held:
    """Hold SIGINT, SIGTERM and SIGHUP back for a few lines; they are delivered
    on leaving. Does nothing where that is not possible (not the main thread)."""

    def __enter__(self):
        try:
            self.old = signal.pthread_sigmask(signal.SIG_BLOCK, _STOP_SIGNALS)
        except (AttributeError, ValueError, OSError):
            self.old = None

    def __exit__(self, *exc):
        if self.old is not None:
            signal.pthread_sigmask(signal.SIG_SETMASK, self.old)


def probe_parent(out: Path) -> None:
    """The run is built beside --out: find out, before any request is made,
    whether a folder can be created there. Signals are held back for the two
    calls so that the probe folder cannot be left behind."""
    try:
        with _signals_held():
            os.rmdir(tempfile.mkdtemp(dir=str(out.parent), prefix=STAGING_PREFIX))
    except OSError as exc:
        raise Refusal(f"cannot create a folder in {str(out.parent)!r}, where the run is built "
                      f"({exc.strerror or exc}). Choose an --out in a folder you can write to.") from None


def publish(staging: Path, out: Path) -> None:
    """Move the finished run into place, or refuse. --out is looked at again
    now: it may hold nothing, and nothing that is there is ever overwritten."""
    changed = Refusal(
        f"{str(out)!r} changed during the run (something else wrote to it or replaced it), "
        "so the run was not put there and is discarded. Nothing in that folder was touched; "
        "run again with a new --out.")
    restore = None
    if os.path.lexists(out):
        if os.path.islink(out) or not os.path.isdir(out):
            raise changed
        try:
            restore = os.stat(out).st_mode & 0o7777
            os.rmdir(out)  # fails unless the folder is still empty
        except OSError:
            raise changed from None
    try:
        os.rename(staging, out)
        if restore is not None:
            os.chmod(out, restore)  # the folder keeps the permissions the user gave it
    except OSError:
        if restore is not None and not os.path.lexists(out):
            try:  # put the user's empty folder back as it was
                os.mkdir(out)
                os.chmod(out, restore)
            except OSError:
                pass
        raise changed from None


def generate(args) -> int:
    if not args.out:
        raise Refusal("--out DIR is required (or --reveal DIR to score a finished run)")
    sources = parse_sources(args.source or [])
    check_service_url(args.service_url, args.allow_remote)
    for flag, value, least in (("--timeout", args.timeout, "more than 0"),
                               ("--max-seconds", args.max_seconds, "more than 0"),
                               ("--warm-seconds", args.warm_seconds, "0 or more")):
        low_ok = value >= 0 if flag == "--warm-seconds" else value > 0
        if not (low_ok and value <= MAX_LIMIT_S):  # also false for nan and inf
            raise Refusal(f"{flag} must be a number of seconds, {least} and at most "
                          f"{MAX_LIMIT_S:g}")
    out = check_out(args.out)
    sentences, skipped = load_sentences(args.sentences)
    seed = args.seed if args.seed is not None else secrets.randbits(63)
    names = [s.name for s in sources]
    files, listening = plan_run(len(sentences), names, seed)

    # Folder sources first: they need no network, and a wrong count or an
    # unusable file stops the run before the speech service is asked for anything.
    clips: dict[tuple[int, str], bytes] = {}
    origins: dict[tuple[int, str], FolderClip] = {}
    metrics: dict[str, str | None] = {}
    for source in sources:
        if source.kind != "folder":
            continue
        folder_clips, metrics[source.name] = read_folder_source(source, len(sentences))
        for index, clip in enumerate(folder_clips, start=1):
            clips[(index, source.name)] = clip.wav
            origins[(index, source.name)] = clip

    # Every argument has been checked; only now is the parent of --out touched.
    probe_parent(out)

    total = len(files)
    print(f"Sources: {len(sources)}. Sentences: {len(sentences)}. Clips: {total}.")
    if skipped:
        print(f"{skipped} line{' starting with # was' if skipped == 1 else 's starting with # were'} "
              "skipped in the sentences file as comments.")

    # All audio is collected in memory before anything is written anywhere.
    service_sources = [s for s in sources if s.kind == "service"]
    wanted = len(service_sources) * len(sentences)
    if service_sources:
        opener = build_opener()
        for voice in dict.fromkeys(s.value for s in service_sources):
            warm_voice(opener, args.service_url, voice, args.timeout)
        told = []

        def on_wait():
            if not told:
                told.append(True)
                print("Speech service: a voice is still loading; waiting up to "
                      f"{args.warm_seconds:g} s for it.", file=sys.stderr)

        done = 0
        for source in service_sources:
            for index, text in enumerate(sentences, start=1):
                try:
                    pcm = synthesize_when_ready(
                        opener, args.service_url, source.value, text, args.timeout,
                        args.max_seconds, args.warm_seconds, on_wait)
                except ServiceFailure as exc:
                    raise Refusal(
                        f"source {source.name!r} failed on sentence {index}: {exc}. "
                        "The run is stopped and nothing was written.", code=1) from None
                clips[(index, source.name)] = pcm_to_wav(pcm)
                done += 1
                print(f"Speech service: {done} of {wanted} clips received.", file=sys.stderr)

    # Build the run in a private folder beside --out; only this folder is ever
    # removed. It becomes --out in one rename, after key.json is in it.
    staging = None
    try:
        staging = Path(tempfile.mkdtemp(dir=str(out.parent), prefix=STAGING_PREFIX))
        for file, pair in files.items():
            (staging / file).write_bytes(clips[pair])
        with open(staging / "sheet.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["sentence", "text", "file", "score"])
            for sentence, group in listening:
                for file in group:
                    writer.writerow([sentence, sentences[sentence - 1], file, ""])
        (staging / "README.txt").write_text(
            readme_text(len(sentences), len(sources), total, out), encoding="utf-8")
        key = {
            "version": KEY_VERSION,
            "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "seed": seed,
            "sentences": sentences,
            "sources": [_source_record(s, args.service_url, metrics) for s in sources],
            "files": {file: _file_record(pair, origins) for file, pair in files.items()},
        }
        # key.json goes last: a folder without it is not a run and cannot be revealed.
        (staging / "key.json").write_text(json.dumps(key, indent=2) + "\n", encoding="utf-8")
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(staging, 0o777 & ~umask)  # mkdtemp made it private; a run is an ordinary folder
        publish(staging, out)
        staging = None
    except OSError as exc:
        raise Refusal(f"could not write the run ({exc}). Nothing was kept.", code=1) from None
    finally:
        if staging is not None:  # any failure or interrupt: remove what this run made, nothing else
            shutil.rmtree(staging, ignore_errors=True)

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
    clip = origins.get(pair)
    if clip is not None:
        record["original_file"] = clip.name
        record["original_sha256"] = clip.original_sha256
        record["audio_sha256"] = clip.audio_sha256
    return record


# ---------------------------------------------------------------- reveal

_SCORE_RE = re.compile(r"^[1-5](\.[0-9]+)?$")  # ASCII digits only


def parse_score(text: str) -> float | None:
    text = text.strip()
    if not _SCORE_RE.match(text):
        return None
    value = float(text)
    return value if MIN_SCORE <= value <= MAX_SCORE else None


def _join(files) -> str:
    return ", ".join(sorted(files, key=natural_key))


def _is_int(value) -> bool:
    return type(value) is int  # bool is not a number here


def _key_is_sound(key) -> bool:
    """True when key.json has the shape this script writes. Hand edits that
    would make the reveal crash or mean nothing are caught here."""
    if not isinstance(key, dict) or not _is_int(key.get("seed")):
        return False
    sentences, sources, files = key.get("sentences"), key.get("sources"), key.get("files")
    if not isinstance(sentences, list) or not sentences:
        return False
    if not all(isinstance(s, str) for s in sentences):
        return False
    if not isinstance(sources, list) or len(sources) < 2:
        return False
    names = []
    for source in sources:
        if not isinstance(source, dict) or not isinstance(source.get("name"), str) or not source["name"]:
            return False
        if source.get("metrics_json") is not None and not isinstance(source["metrics_json"], str):
            return False
        names.append(source["name"])
    if len(set(names)) != len(names):
        return False
    if not isinstance(files, dict) or len(files) != len(sentences) * len(names):
        return False
    seen = set()
    for file, record in files.items():
        if not isinstance(file, str) or not isinstance(record, dict):
            return False
        sentence, name = record.get("sentence"), record.get("source")
        if not _is_int(sentence) or not 1 <= sentence <= len(sentences) or name not in names:
            return False
        if (sentence, name) in seen:
            return False
        seen.add((sentence, name))
    return True


def load_key(folder: Path) -> dict:
    path = folder / "key.json"
    if not path.is_file():
        raise Refusal(f"{str(folder)!r} holds no key.json; it is not a finished tts_ab run")
    damaged = Refusal("key.json is damaged or incomplete; this run cannot be revealed")
    try:
        key = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        raise damaged from None
    if isinstance(key, dict) and _is_int(key.get("version")) and key["version"] != KEY_VERSION:
        raise Refusal(f"key.json version {key['version']} is not one this script reads")
    if not isinstance(key, dict) or not _is_int(key.get("version")) or not _key_is_sound(key):
        raise damaged
    return key


def _decode_scores(raw: bytes) -> str | None:
    """UTF-8, with or without its byte order mark; UTF-16 only behind its mark."""
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return None
    try:
        if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return None if "\x00" in text else text


def read_scores(folder: Path, key_files) -> dict[str, float]:
    """Return {file: score} for exactly the files in the key, or refuse.

    The refusal names files only. It never says what a file is.
    """
    path = folder / "scores.csv"
    if not path.is_file():
        raise Refusal(
            f"no scores.csv in {str(folder)!r}. Score every clip first (see README.txt); "
            "nothing is revealed before that.")
    not_utf8 = Refusal(
        'scores.csv is not UTF-8 text. Save it again and choose "CSV UTF-8" as the file '
        "type. Nothing is revealed.")
    try:
        text = _decode_scores(path.read_bytes())
    except OSError as exc:
        raise Refusal(f"cannot read scores.csv: {exc}. Nothing is revealed.") from None
    if text is None:
        raise not_utf8
    try:
        rows = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise Refusal(f"scores.csv could not be read as a CSV file ({exc}). "
                      "Nothing is revealed.") from None
    header = [cell.strip().lower() for cell in rows[0]] if rows else []
    name_column = "file" if "file" in header else "filename"
    if name_column not in header or "score" not in header:
        raise Refusal(
            "scores.csv must start with a header line that has the columns file and score "
            "(file,score; filename,score is read too). Nothing is revealed.")
    file_col, score_col = header.index(name_column), header.index("score")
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


def audio_check(folder: Path, key: dict) -> tuple[list[str], int]:
    """Compare each folder clip's samples with the hash recorded when the run
    was generated. Returns (lines to print, number of clips that are missing
    or differ); no lines for a key without hashes."""
    recorded = {file: record["audio_sha256"] for file, record in key["files"].items()
                if isinstance(record.get("audio_sha256"), str)}
    if not recorded:
        return [], 0
    problems = []
    for file in sorted(recorded, key=natural_key):
        try:
            raw = (folder / file).read_bytes()
        except OSError:
            problems.append(f"  {file}: not in the folder")
            continue
        try:
            same = hashlib.sha256(parse_wav(raw).data).hexdigest() == recorded[file]
        except WavProblem:
            same = False
        if not same:
            problems.append(f"  {file}: the audio differs from what was recorded")
    held = len(recorded) - len(problems)
    return ["", "Audio of the clips that came from folders",
            f"  {held} of {len(recorded)} clips still hold the audio recorded in key.json "
            "(audio_sha256, taken from the files supplied)."] + problems, len(problems)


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
    lines, wrong = audio_check(folder, key)
    for line in lines:
        print(line)
    return 1 if wrong else 0


# ---------------------------------------------------------------- command line

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tts_ab.py",
        description="Blind listening test for two or more text-to-speech sources: "
                    "write shuffled clips to score, then reveal the result.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", metavar="DIR",
                        help="folder for a new run: absent, or an empty real folder "
                             "(see \"the output folder\" below)")
    parser.add_argument("--source", action="append", metavar="NAME=KIND:VALUE",
                        help="a source to compare; give it two or more times (see below)")
    parser.add_argument("--sentences", metavar="FILE",
                        help="UTF-8 text, one sentence per line. Blank lines are skipped; so is "
                             "any line starting with #, and the run says how many "
                             f"(default: {len(BUILTIN_SENTENCES)} built-in sentences)")
    parser.add_argument("--seed", type=int, metavar="N",
                        help="seed for the shuffle (default: a fresh random one, saved in key.json)")
    parser.add_argument("--service-url", default=DEFAULT_SERVICE_URL, metavar="URL",
                        help=f"the local speech service (default: {DEFAULT_SERVICE_URL})")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, metavar="SECONDS",
                        help="longest silence allowed on a request to the service, not its "
                             f"whole length (default: {DEFAULT_TIMEOUT_S:g}; see below)")
    parser.add_argument("--max-seconds", type=float, default=DEFAULT_MAX_SECONDS, metavar="SECONDS",
                        help="longest one request to the service may take in all "
                             f"(default: {DEFAULT_MAX_SECONDS:g})")
    parser.add_argument("--warm-seconds", type=float, default=DEFAULT_WARM_SECONDS, metavar="SECONDS",
                        help="how long to keep retrying a request while a voice is still "
                             f"loading (default: {DEFAULT_WARM_SECONDS:g}; 0 does not wait)")
    parser.add_argument("--allow-remote", action="store_true",
                        help="let --service-url name a host other than this machine")
    parser.add_argument("--reveal", nargs="?", const="", metavar="DIR",
                        help="print the result of the scored run in DIR; refuses until "
                             "scores.csv covers every clip")
    return parser


def _on_signal(signum, frame):
    # From the first signal on, further ones are ignored until main() has
    # finished cleaning up; a second signal must not interrupt the clean-up.
    for other in _STOP_SIGNALS:
        try:
            signal.signal(other, signal.SIG_IGN)
        except (ValueError, OSError):
            pass
    if signum == signal.SIGINT:
        raise KeyboardInterrupt
    raise Signalled(signum)


def main(argv: list[str] | None = None) -> int:
    modes = []
    for stream in (sys.stdout, sys.stderr):
        try:  # text a terminal cannot show is printed escaped, never a crash
            before = stream.errors
            stream.reconfigure(errors="backslashreplace")
            modes.append((stream, before))
        except (AttributeError, ValueError, OSError):
            pass
    previous = {}
    try:
        args = build_parser().parse_args(argv)
        # A kill, or a closed terminal window (SIGHUP), cleans up exactly as
        # Ctrl-C does. A signal that is being ignored (nohup) stays ignored,
        # and one that something else handles is left to it.
        for signum in _STOP_SIGNALS:
            try:
                current = signal.getsignal(signum)
                ours = signal.default_int_handler if signum == signal.SIGINT else signal.SIG_DFL
                if current is ours or current == ours:
                    previous[signum] = signal.signal(signum, _on_signal)
            except (ValueError, OSError):
                pass  # not the main thread: nothing to install
        if args.reveal is not None:
            return reveal(args)
        return generate(args)
    except Refusal as exc:
        print(f"tts_ab: {exc}", file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        print("tts_ab: interrupted. Nothing was written.", file=sys.stderr)
        return 130
    except Signalled as stop:
        print("tts_ab: stopped by a signal. Nothing was written.", file=sys.stderr)
        return 128 + stop.signum
    finally:
        for signum, handler in previous.items():
            if handler is not None:  # None: the old handler was not set from Python
                try:
                    signal.signal(signum, handler)
                except (ValueError, OSError):
                    pass
        for stream, before in modes:
            try:
                stream.flush()
                stream.reconfigure(errors=before)
            except (AttributeError, ValueError, OSError):
                pass


if __name__ == "__main__":
    raise SystemExit(main())
