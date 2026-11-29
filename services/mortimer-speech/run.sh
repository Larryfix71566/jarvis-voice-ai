#!/usr/bin/env bash
# Local speech service (127.0.0.1:7863). Own venv, own numpy 2; never the bot's.
# Setup once:  bash services/mortimer-speech/setup.sh
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
if [ ! -x .venv/bin/python ]; then
  echo "Speech environment missing. Run: bash $DIR/setup.sh" >&2
  exit 1
fi
exec .venv/bin/python mortimer_speech.py
