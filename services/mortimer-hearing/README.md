# Hearing on this Mac

Two on-device choices, both off by default. Deepgram stays the default.

## Apple (`JARVIS_STT_PROVIDER=apple`)

The recogniser built into macOS 26 and later: free, no key, and the sound stays
on this Mac. The recognised **text** still goes to the reasoning service.

```sh
services/mortimer-hearing/setup_apple.sh   # once: builds the helper, fetches Apple's English model
# then JARVIS_STT_PROVIDER=apple in .env, and restart the bot. The app needs no change.
python -m tests.evals.apple_hearing_replay # computer-spoken check of the whole path
python scripts/compare_hearing.py          # read ten sentences, score each recogniser
```

`jarvis/bot/apple_hearing.py` takes the cloud recogniser's place, so the wake
word, speaker gate, privacy checks and talking over a reply work as before.
Silero decides when someone is talking; only that sound and 0.8 s before it are
recognised, by a helper run with network access denied. Each utterance gets its
own session: a fast pass whose early words notice an interruption, and an exact
pass for the finished words, sent when the VAD stop window ends the turn.

If the helper stops it is restarted up to three times a minute. After that
Mortimer says it cannot hear; typing still works. Nothing switches back to a
cloud service by itself. To go back, set `JARVIS_STT_PROVIDER=deepgram`.

# Cohere Nano candidate (`JARVIS_STT_PROVIDER=local`)

This is an opt-in WS-44 development package for Apple Silicon. The installed
default remains Deepgram. Local mode sends 16 kHz signed mono microphone
samples to the matching bot on 127.0.0.1 only. The bot runs Silero, then sends
bounded utterances by pipe to a network-denied MLX worker. It starts no listener.
The bot can still send eligible **text** to the configured reasoning service.
Local hearing does not make a cloud reasoning session offline.

## Provision a separate candidate

Use a private directory on local disk, outside the repo. Use an approved
copy of the Apache 2.0 Nano snapshot named in `nano.json`, including its
license and exactly the files listed there. Materialize regular files under
`$ROOT/nano` without links or a download cache. Never use a writable
shared directory or a model-supplied Python environment. Create a fresh
environment from the approved wheel cache. Keep the bot on its own lock.

```sh
umask 077
uv venv --offline --python python3.12 --no-project "$ROOT/nano-env"
uv pip install --offline --link-mode copy --python "$ROOT/nano-env/bin/python" \
  -r services/mortimer-hearing/requirements.txt
# From the repo root using the bot's Python with Swift dependencies cached
python -m tests.evals.local_hearing_loopback "$ROOT"
```

The test uses system-generated speech, a temporary loopback port and a
stand-in session that records dispositions. It uses the real native WebSocket,
serializer, Silero and Nano. It kills its own worker and checks the app-message
path. A passing run prints `PASS ready public private revoked typed`.
The worker checks network denial, model digests and package versions on every
start. It never downloads missing files. Treat the installed Python environment
as trusted code.

## Candidate launch and recovery

Set `JARVIS_STT_PROVIDER=local` in **both** process environments before
launch. The bot also needs `JARVIS_LOCAL_ASR_DIR` equal to the absolute
path of `$ROOT`. The app supports the same provider setting through its
UserDefaults. It requires an HTTP bot URL on literal 127.0.0.1 and native
audio. Wake monitoring and WebRTC are unavailable in this mode. A bot-only
.env edit cannot switch the app. Reconnect after restarting both processes.
Wait for Cohere Nano on this Mac before speaking.

After connecting, unmuting or a capture gap, allow at least 320 ms of quiet
before speech. Incomplete onsets are discarded. The normal VAD stop setting
defaults to 2.5 s. Local mode clamps it to at least 1.6 s because a shorter
window split a quiet aside. Releasing push-to-talk commits an active turn.
Ordinary mute cancels it. A stop command can interrupt playback early without
sending an interim transcript to the conversation. The existing public-text
grammar stays narrow. Unknown and private requests receive a fixed refusal.
An enabled speaker gate requires a working profile and a positive match.

Missing or corrupt assets, excessive backlog, overlong speech, worker exit and
protocol failures stop hearing. Type while unavailable. Restore the last
verified **local** directory and reconnect with a new session. Keep local mode
selected through recovery. Clearing the setting on both sides or explicitly
selecting deepgram sends audio to a cloud service and requires an operator
decision. Do not use that as automatic recovery.

Physical microphone, wake behavior, echo, timing through audible playback,
outbound traffic observation and three-day stability remain release checks.
