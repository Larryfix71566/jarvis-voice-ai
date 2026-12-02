#!/usr/bin/env bash
# One-time setup: venv + dependencies + Kokoro model download (about 330 MB).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
PY="${MORTIMER_SPEECH_PYTHON:-python3}"
DESIGNED=0
ISOLATION=0
for arg in "$@"; do
  case "$arg" in
    --designed) DESIGNED=1 ;;
    --full-isolation) DESIGNED=1; ISOLATION=1 ;;
    *) echo "unknown option: $arg (supported: --designed, --full-isolation)" >&2; exit 2 ;;
  esac
done
if [ "$ISOLATION" = "1" ]; then
  if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
    echo "Full Isolation requires an Apple silicon Mac" >&2; exit 1
  fi
  xcrun --find swiftc >/dev/null
  if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
    echo "Full Isolation requires Python 3.12 or newer" >&2; exit 1
  fi
fi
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
if [ "$ISOLATION" = "1" ]; then
  .venv/bin/python -m pip install -r requirements-full-isolation.txt
  helper_tmp="$(mktemp -d .venv/bin/.mortimer-pitch.XXXXXX)"
  trap 'rm -rf "$helper_tmp"' EXIT
  xcrun swiftc -O full_isolation_pitch.swift -o "$helper_tmp/mortimer-full-isolation-pitch"
  mv -f "$helper_tmp/mortimer-full-isolation-pitch" .venv/bin/
fi
echo "Done. Start with: bash $DIR/run.sh"
