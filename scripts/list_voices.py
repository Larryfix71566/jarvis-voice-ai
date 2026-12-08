#!/usr/bin/env python3
"""List the voice catalog and what the local speech service offers.

Usage: python3 scripts/list_voices.py

Prints every entry of config/voices.yaml (id | label | local_voice) and
which one is `default:`. Then asks the local speech service what it offers
(GET /voices, 2 s) and marks each catalog voice as offered or not; for a
designed voice it adds the load state from GET /health. When the service
does not answer, the catalog is still printed and the script says so.

The service address is JARVIS_LOCAL_TTS_URL from the environment or .env,
else http://127.0.0.1:7863. Standard-library HTTP only; it reads no key.
Exit code 0 unless the catalog file cannot be read.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import yaml  # noqa: E402

from jarvis.bot.providers import DEFAULT_LOCAL_TTS_URL, DESIGNED_VOICE_PREFIX  # noqa: E402

VOICES_PATH = REPO_ROOT / "config" / "voices.yaml"
TIMEOUT_S = 2.0


def load_catalog(path: Path = VOICES_PATH) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {"default": data["default"], "voices": data["voices"]}


def service_url(environ: dict | None = None, env_file: Path | None = None) -> str:
    """JARVIS_LOCAL_TTS_URL from the environment, else from .env, else the default."""
    env = os.environ if environ is None else environ
    value = (env.get("JARVIS_LOCAL_TTS_URL") or "").strip()
    if not value:
        path = REPO_ROOT / ".env" if env_file is None else env_file
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("JARVIS_LOCAL_TTS_URL="):
                    value = line.partition("=")[2].strip().strip('"').strip("'")
    return (value or DEFAULT_LOCAL_TTS_URL).rstrip("/")


def get_json(url: str, timeout: float = TIMEOUT_S):
    """The JSON body of a GET, or None when there is no usable answer."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read(1_000_000).decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def service_voices(base_url: str, fetch=get_json) -> tuple[list[str], dict] | None:
    """(voice ids, designed-voice states) from the speech service, or None
    when GET /voices gives no usable answer."""
    body = fetch(f"{base_url}/voices")
    listed = body.get("voices") if isinstance(body, dict) else None
    if not isinstance(listed, list):
        return None
    health = fetch(f"{base_url}/health")
    states = health.get("designed") if isinstance(health, dict) else None
    return [v for v in listed if isinstance(v, str)], states if isinstance(states, dict) else {}


def render(catalog: dict, base_url: str, offered: tuple[list[str], dict] | None) -> list[str]:
    lines = [f"Voice catalog ({VOICES_PATH.relative_to(REPO_ROOT)}), default: {catalog['default']}"]
    for voice in catalog["voices"]:
        local_voice = voice.get("local_voice", "")
        if offered is None:
            status = ""
        elif local_voice not in offered[0]:
            status = " | NOT offered"
        else:
            status = " | offered"
            if local_voice.startswith(DESIGNED_VOICE_PREFIX) and local_voice in offered[1]:
                status += f" ({offered[1][local_voice]})"
        lines.append(f"{voice['id']} | {voice['label']} | {local_voice}{status}")
    if offered is None:
        lines.append(
            f"The local speech service did not answer GET {base_url}/voices within "
            f"{TIMEOUT_S:g} s, so what it offers is not shown. "
            "Start it with services/mortimer-speech/run.sh.")
    else:
        lines.append(
            f"The local speech service at {base_url} offers {len(offered[0])} voice(s); "
            "a catalog entry can name any of them as its local_voice.")
    return lines


def main() -> int:
    catalog = load_catalog()
    base_url = service_url()
    for line in render(catalog, base_url, service_voices(base_url)):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
