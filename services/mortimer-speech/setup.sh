#!/usr/bin/env bash
# One-time setup: venv + dependencies + Kokoro model download (about 330 MB).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
PY="${MORTIMER_SPEECH_PYTHON:-python3}"
DESIGNED=0
for arg in "$@"; do
  case "$arg" in
    --designed) DESIGNED=1 ;;
    *) echo "unknown option: $arg (supported: --designed)" >&2; exit 2 ;;
  esac
done
"$PY" -m venv .venv
if [ "$DESIGNED" = "1" ]; then
  if ! .venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "the designed voice needs Python 3.11 or newer; rerun with MORTIMER_SPEECH_PYTHON=python3.12 ./setup.sh --designed after removing .venv" >&2
    exit 1
  fi
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python mortimer_speech.py --download
if [ "$DESIGNED" = "1" ]; then
  .venv/bin/python -m pip install -r requirements-designed.txt
fi
echo "Done. Start with: bash $DIR/run.sh"
