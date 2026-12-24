---
date: 2026-12-24
system: claude
rows: [WS-44]
prs: [587]
---

# WS-44: hearing with the recogniser built into macOS

System: Claude. Session: https://claude.ai/code/session_01EHREEX7dEfVrfnPJtoEBza. Branch: `claude/ws44-apple-hearing-20261224` into `next`, on top of #586.

Request (Larry, 2026-12-24): "is there a free option for voice? ... Don't want the data going everywhere", then "can we go with the apple voice hearing?".

## What changed

- `JARVIS_STT_PROVIDER=apple`, off by default. `jarvis/bot/apple_hearing.py` stands where the Deepgram service does; `services/mortimer-hearing/apple_speech.swift` is the helper it talks to by pipe, run with network access denied. `setup_apple.sh` builds it and fetches Apple's English model once.
- Each utterance gets its own pair of sessions. Measured reasons, macOS 27.0.1:
  - one session kept across utterances lost the first words of a later sentence;
  - the fast mode gives words after about 1.1 s but was less accurate on real recordings; the exact mode gives nothing for about 4 s;
  - both modes inside one session share whichever starts first.
- `finalize(through:)` with the exact end time never returned until more sound came; finishing the input does.
- Finished words end the turn (`LocalFinalStop`). The smart-turn strategy is reset by early words mid-sentence.
- No cloud fallback. A lost helper is restarted three times a minute at most, then Mortimer says so once and the ring shows it. No speech usage is billed under `apple`.
- `scripts/compare_hearing.py`: ten sentences read once, scored for Apple, Nano and (with `--cloud`) Deepgram.

For the batch to record in §3 under WS-44: the value `apple` of `JARVIS_STT_PROVIDER`. No new port, label, variable or migration.

## What was measured

All with computer speech unless stated, on Larry's M5, 16 GB.

- Finished words 0.06 to 0.12 s after the end of the sound; 50 of 50 quick repeats identical; about 11% of one core while someone talks, 0.1% idle.
- Whole path with real Silero and turn rules (`tests/evals/apple_hearing_replay.py`): PASS. Turns end about 2.4 s after the last word, which is the 2.5 s VAD window. A 1.8 s pause stays one turn. Talking over a reply interrupted it.
- Ten test sentences: Apple 1 mistake in 89 words, Nano 0.
- Larry's 20 saved clips from August (`data/speaker_captures`, never sent anywhere, no reference text): Apple agreed with Nano on 84% of words; where they differed Nano usually read more sensibly ("Mortimer" against "motor my").

## Not done

- Nobody's live voice, microphone or room has been tried. Larry runs `compare_hearing.py` before any switch.
- Not compared with Deepgram: that needs the stored key, and Larry runs it.
- Speech too quiet for Silero is not recognised; Deepgram heard the whole stream.
- CI does not build the helper; it is built on the Mac.
- Not tried in the installed app, on a phone, or with the speaker gate on.
- Production unchanged. Switching needs a release, `setup_apple.sh` in the production checkout and the `.env` line.

## What was run

- `tests/unit` and `tests/ci`, isolated: 10,717 passed, 132 skipped (they need release-only setup). `tests/integration`: 278 passed, 4 skipped.
- New: 13 cases in `tests/unit/test_apple_hearing.py` against a stand-in helper (restart, silence, refusal, lead-in, late early words) and one wiring case.
- No Swift app code changed.
