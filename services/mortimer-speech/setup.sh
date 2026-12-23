#!/usr/bin/env bash
# One-time setup: venv + dependencies + Kokoro model download (about 330 MB).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
PY="${MORTIMER_SPEECH_PYTHON:-python3}"
DESIGNED=0
ISOLATION=0
HELPER_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --designed) DESIGNED=1 ;;
    --full-isolation) DESIGNED=1; ISOLATION=1 ;;
    --pitch-helper) HELPER_ONLY=1 ;;
    *) echo "unknown option: $arg (supported: --designed, --full-isolation, --pitch-helper)" >&2; exit 2 ;;
  esac
done

# Built beside its final place and moved in whole, so a failed build leaves the
# working helper alone and a running service never sees half a file.
build_pitch_helper() {
  helper_tmp="$(mktemp -d .venv/bin/.mortimer-pitch.XXXXXX)"
  trap 'rm -rf "$helper_tmp"' EXIT
  xcrun swiftc -O full_isolation_pitch.swift -o "$helper_tmp/mortimer-full-isolation-pitch"
  if [ "$("$helper_tmp/mortimer-full-isolation-pitch" --capabilities </dev/null)" != "tune-1" ]; then
    echo "the new pitch helper does not answer as expected; the old one was kept" >&2; exit 1
  fi
  mv -f "$helper_tmp/mortimer-full-isolation-pitch" .venv/bin/
}

if [ "$HELPER_ONLY" = "1" ]; then
  # Rebuild only the helper: no packages, no downloads, no change to the voice.
  if [ ! -x .venv/bin/python ]; then
    echo "no .venv here; run setup.sh --full-isolation first" >&2; exit 1
  fi
  build_pitch_helper
  echo "Pitch helper rebuilt. Restart the speech service so it notices."
  exit 0
fi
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
  build_pitch_helper
fi
echo "Done. Start with: bash $DIR/run.sh"
