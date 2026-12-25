---
date: 2026-12-24
system: claude
rows: [WS-44]
prs: [588]
---

# WS-44: compare a voice with its sample while tuning it

System: Claude. Session: https://claude.ai/code/session_01EHREEX7dEfVrfnPJtoEBza. Branch: `claude/ws44-voice-compare-20261224` into `next`.

Request (Larry, 2026-12-24): "Can we use this sample to create the prompt to create our own version that we could use the new voice editing page to tweak", then "I'd like to have both the sample and the copy in the page for direct comparison when editing".

## What changed

- **Compare section** in the Voice tab, for a designed voice whose `voice.json` names a clip: play the sample, this voice saying the same words with the sliders as they are, or both. A checkbox makes a released slider play both.
- **Speech service:** optional `compare` in `voice.json`, listed in that voice's `GET /tuning` row, played from `GET /compare/{voice}`. The clip never reaches a model, and a bad one never costs the voice.
- **A designed voice loads when chosen in the tab.** Since #583 designed voices load on demand, so without a conversation the tab said "still loading" with no way forward: Revert is disabled when nothing changed.
- The tab opens on the voice Mortimer is using, not always Daniel.

For the batch to record in §3 under WS-44: the route `GET /compare/{voice}` on 7863 and the `compare` key of `voice.json`. No new port, label, variable or migration. `services/mortimer-speech/mortimer_speech.py` was also in Codex's CX-46 slice, which is merged (#583, #584); its loading and generation code is unchanged.

## The new Jarvis voice (local only, nothing committed)

The reference clip in use until now is a sample from the film Iron Man (Larry, 2026-12-24), and the model copies the voice in its reference. Larry asked for our own version instead. The sample was measured (median pitch 121 Hz, 96 to 167 Hz, about 190 words a minute, almost no pauses), three descriptions were written from the numbers without naming the film or the actor, and Qwen3-TTS VoiceDesign made nine takes from the words alone, offline. Three became working voices: median pitch 122, 124 and 109 Hz on the sample's sentence. Larry picks one by ear. No audio was model input.

## Not done

- Not installed; production unchanged. Larry has not picked a voice.
- Not tried in the installed app.

## What was run

- `tests/unit` and `tests/ci`, isolated: 10,725 passed, 132 skipped (they need release-only setup).
- MortimerHost: 867 run, 24 assertion failures, the same number as earlier the same day in `WindowVisibilityTests` with the Mac locked; the failing names were not listed this time. All 29 `VoiceTuningModelTests` pass.
- The tab's real client and model against the real service and a new voice on a spare port: a cold voice loaded and showed 20 sliders, "both" played the sample and then the voice. A capture of the page looked right.
