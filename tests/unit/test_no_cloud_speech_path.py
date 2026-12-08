"""No cloud speech-out path remains (WS-44; closure plan 10.4 row 11).

The standing requirement (ROADMAP 5.1, 2026-12-06) is that speech is local,
with no cloud fallback. The ElevenLabs code was removed in 2026-12; this
test fails if it comes back: no Python file under jarvis/ or scripts/ may
import the pipecat ElevenLabs service or the vendor SDK, and none may
mention the vendor at all, with two recorded exceptions that are checked
line by line:

- jarvis/bot/providers.py keeps ONE line, the table of removed provider
  values, so an old `.env` that still says `JARVIS_TTS_PROVIDER=elevenlabs`
  gets a refusal that names what was removed (tests/unit/test_tts_providers.py).
- scripts/spoken_acceptance.py keeps comment lines that describe a 2026-08
  observation. It never used the vendor: no import, no URL, no key.

Source-grep on purpose: an import is caught even on a path no test runs.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = ("jarvis", "scripts")

WORD = re.compile(r"elevenlabs", re.IGNORECASE)
IMPORT = re.compile(
    r"pipecat\.services\.elevenlabs"
    r"|^\s*(?:from|import)\s+elevenlabs\b",
    re.IGNORECASE | re.MULTILINE)

TOMBSTONE_FILE = "jarvis/bot/providers.py"
COMMENT_ONLY_FILE = "scripts/spoken_acceptance.py"


def _python_files() -> list[Path]:
    files = [path for name in SCAN_DIRS for path in sorted((REPO_ROOT / name).rglob("*.py"))
             if "__pycache__" not in path.parts]
    assert len(files) > 100, "the scan found too few files to mean anything"
    return files


def _rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _mentions(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if WORD.search(line)]


def test_no_python_file_imports_a_cloud_tts_service():
    offenders = [_rel(path) for path in _python_files()
                 if IMPORT.search(path.read_text(encoding="utf-8"))]
    assert offenders == []


def test_the_vendor_is_named_only_in_the_two_recorded_places():
    named = sorted(_rel(path) for path in _python_files() if _mentions(path))
    assert set(named) <= {TOMBSTONE_FILE, COMMENT_ONLY_FILE}, named


def test_the_provider_factory_keeps_exactly_the_one_refusal_line():
    lines = _mentions(REPO_ROOT / TOMBSTONE_FILE)
    assert lines == ['TTS_REMOVED_PROVIDERS = {"elevenlabs": "ElevenLabs"}']


def test_the_acceptance_script_only_mentions_it_in_comments():
    lines = _mentions(REPO_ROOT / COMMENT_ONLY_FILE)
    assert all(line.lstrip().startswith("#") for line in lines), lines


def test_the_removed_value_is_not_an_accepted_provider():
    from jarvis.bot import providers

    assert providers.TTS_PROVIDERS == ("kokoro", "designed")
    assert not set(providers.TTS_REMOVED_PROVIDERS) & set(providers.TTS_PROVIDERS)


def test_the_cloud_only_scripts_are_gone():
    for name in ("sync_voices.py", "probe_tts.py"):
        assert not (REPO_ROOT / "scripts" / name).exists(), name


def test_the_voice_catalog_carries_no_cloud_voice_ids():
    text = (REPO_ROOT / "config" / "voices.yaml").read_text(encoding="utf-8")
    assert not WORD.search(text) and "voice_id" not in text
