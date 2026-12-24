#!/usr/bin/env bash
# Build the helper that lets Mortimer hear with macOS's own speech recogniser
# (JARVIS_STT_PROVIDER=apple) and fetch Apple's English model once. Needs macOS
# 26 or later and Xcode's command line tools. Safe to run again.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p bin
# Built aside and moved in whole, so a failed build keeps the working helper.
tmp="$(mktemp -d bin/.apple-hearing.XXXXXX)"
trap 'rm -rf "$tmp"' EXIT
xcrun swiftc -O -parse-as-library apple_speech.swift -o "$tmp/mortimer-apple-hearing"
[ "$("$tmp/mortimer-apple-hearing" --capabilities </dev/null)" = "apple-1" ] \
  || { echo "the new helper does not answer as expected; nothing was replaced" >&2; exit 1; }
"$tmp/mortimer-apple-hearing" --install
mv -f "$tmp/mortimer-apple-hearing" bin/
echo "Apple hearing is ready."
