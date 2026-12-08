---
date: 2026-12-08
system: claude
rows: [WS-44]
prs: [474]
---
# WS-44: the comparison tool and the ElevenLabs removal move to Claude

System: Claude Fable 5.2, in Larry's Claude session that began 2026-12-07 ("complete work on - Voice and conversation from the roadmap, use sub-agents when possible"). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

- **Larry's direction:** Claude reported three items it was holding back and why: turn-end option (b) (closure plan §10.7 decision 3 is Larry's), removing the ElevenLabs code (§10.4 row 11, gated on Larry accepting the local voice), and `scripts/tts_ab.py` (claimed by Codex). Larry answered on 2026-12-08 at 02:16 UTC: "you can take all of it".
- **Change (docs only):** WS-44's Owner, Where and Scope lines record that package 4 (`scripts/tts_ab.py`) moves from Codex to Claude and that §10.4 rows 10 and 11 are Claude's to build now, with the files they may touch. §3 gains two "reserved before use" lines for what the removal changes: the `JARVIS_TTS_PROVIDER` values (`kokoro` default, `designed`; `elevenlabs` an error) and the `JARVIS_LOCAL_TTS_VOICE` default (`bm_daniel`). No status line, checklist box or other row changes.
- **Codex's claim:** #459 claimed package 4 on 12-05. No `codex/ws44-tts-ab-20261205` branch exists on the remote (checked with `git ls-remote` on 2026-12-08 at about 02:20 UTC), so no Codex work is replaced. Under §0 rule 14 the row is updated before the code PR opens.
- **Turn-end option (b) is released but not started.** A harness built from pipecat 1.4.0's real turn classes, wired as `jarvis/bot/pipeline.py` wires them, closed every turn on the finalized transcript, about 1 ms after it opened, whatever the VAD stop frame did. If the live bot behaves the same way, `JARVIS_VAD_STOP_SECS` is not what ends turns and option (b) as written would change the wrong thing. That needs the `TURN` lines from a real bot log and the setting's live value before any code; Claude asked Larry for both. The harness is not a live trace: VAD, speech-to-text, the model and speech were stand-ins.
- **Evidence:** `python3 scripts/check_roadmap.py` on this branch: `roadmap check: 0 errors, 0 warnings`.
- **Next:** larry: merge. claude: open the `tts_ab` PR into `next`; finish and open the removal PR (it stays open until Larry has rebuilt the app and listened).
