# Local Mac hearing candidate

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
