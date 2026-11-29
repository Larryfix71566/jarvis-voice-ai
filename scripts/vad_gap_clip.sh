#!/usr/bin/env bash
# Rebuild the DEVIATIONS.md D-010 two-phrase test clip with exactly 2.000 s of
# silence between the phrases (the original TTS-made file drifted to 2.699 s).
# Replay it at JARVIS_VAD_STOP_SECS=2.5, 1.2 and 0.8 and watch whether the
# utterance still lands as ONE turn. macOS only: uses `say`, then ffmpeg when
# present, else afconvert plus a shell-built silence file.
#
#   scripts/vad_gap_clip.sh [out.wav]        # default data/vad_gap_clip.wav
#
# Phrases (D-010): "Remind me to buy milk." / "Tomorrow at seven AM."
set -euo pipefail

OUT="${1:-data/vad_gap_clip.wav}"
PHRASE_A="Remind me to buy milk."
PHRASE_B="Tomorrow at seven AM."
RATE=16000

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "vad_gap_clip.sh needs macOS (say, afconvert)." >&2
  exit 1
fi
command -v say >/dev/null || { echo "say not found" >&2; exit 1; }

mkdir -p "$(dirname "$OUT")"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

say -o "$TMP/a.aiff" "$PHRASE_A"
say -o "$TMP/b.aiff" "$PHRASE_B"

if command -v ffmpeg >/dev/null; then
  # 16 kHz mono 16-bit PCM; trim edge silence so the gap is the only gap.
  TRIM="silenceremove=start_periods=1:start_threshold=-50dB:stop_periods=1:stop_threshold=-50dB:stop_duration=0.3"
  for p in a b; do
    ffmpeg -loglevel error -y -i "$TMP/$p.aiff" -af "$TRIM" -ar $RATE -ac 1 -c:a pcm_s16le "$TMP/$p.wav"
  done
  ffmpeg -loglevel error -y -f lavfi -i "anullsrc=r=$RATE:cl=mono" -t 2.000 -c:a pcm_s16le "$TMP/gap.wav"
  printf "file '%s'\nfile '%s'\nfile '%s'\n" "$TMP/a.wav" "$TMP/gap.wav" "$TMP/b.wav" > "$TMP/list.txt"
  ffmpeg -loglevel error -y -f concat -safe 0 -i "$TMP/list.txt" -c:a pcm_s16le "$OUT"
else
  # No ffmpeg: afconvert to raw-compatible WAV, build 2.000 s of zeros
  # (16000 Hz * 2 s * 2 bytes = 64000 bytes) and join with python3's wave module.
  echo "ffmpeg not found; falling back to afconvert (phrase edges are not trimmed)." >&2
  for p in a b; do
    afconvert -f WAVE -d "LEI16@$RATE" -c 1 "$TMP/$p.aiff" "$TMP/$p.wav"
  done
  python3 - "$TMP/a.wav" "$TMP/b.wav" "$OUT" "$RATE" <<'PY'
import sys, wave
a, b, out, rate = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
with wave.open(a) as wa, wave.open(b) as wb, wave.open(out, "wb") as wo:
    wo.setnchannels(1); wo.setsampwidth(2); wo.setframerate(rate)
    wo.writeframes(wa.readframes(wa.getnframes()))
    wo.writeframes(b"\x00\x00" * (rate * 2))  # exactly 2.000 s
    wo.writeframes(wb.readframes(wb.getnframes()))
PY
fi

echo "wrote $OUT"
if command -v ffmpeg >/dev/null; then
  echo "gap check (expect one silence of ~2.000 s):"
  ffmpeg -hide_banner -i "$OUT" -af silencedetect=noise=-45dB:d=1.0 -f null - 2>&1 | grep -E "silence_(start|end|duration)" || true
fi
echo "Replay at JARVIS_VAD_STOP_SECS=2.5, 1.2 and 0.8, then: python3 scripts/latency_probe.py --metric vad_stop <bot.log>"
