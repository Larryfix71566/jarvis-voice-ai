#!/usr/bin/env bash
# One-time setup: venv + dependencies + Kokoro model download (about 330 MB).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
PY="${MORTIMER_SPEECH_PYTHON:-python3}"
"$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python mortimer_speech.py --download
echo "Done. Start with: bash $DIR/run.sh"
