---
date: 2026-12-22
system: claude
rows: [WS-44]
prs: [571]
---

# WS-44: tune the local voice live, with a page at /tune

System: Claude Opus 5.6, sub-agents included. Larry, 2026-12-22: "I want to add sliders that adjust the relevant parts of Mortimer's local voice so I can tune it." He chose design A (current and new side by side) with "Keep this try" and a menu of all the English voices. Claim: #569 (CX-45).

## Change

- `http://127.0.0.1:7863/tune`, served by the speech service: play the current voice, move sliders, hear the change from the same place in the sentence, compare, save, reset.
- Settings apply from the next sentence, with no restart. They are kept per voice in `services/mortimer-speech/models/tuning.json` (git-ignored). No bot change, environment variable, port or launchd label.
- Jarvis: pitch, pace, warmth, body, clarity, crispness, expressiveness, volume, and an advanced section. Kokoro voices: pace and volume.
- Previews use a fixed random seed, because the designed voice says a line differently each time. Live speech stays unseeded.
- Live speech stops a running preview. If saved settings fail before any audio, that sentence is spoken with the original sound and the page says so.
- The service now refuses requests from other websites. Before, any page open in a browser could make it speak.
- `setup.sh --pitch-helper` rebuilds only the pitch helper. Pitch and pace need the rebuilt one.

## Evidence

- 259 speech tests pass, none skipped (100 of them existed before).
- With nothing saved, output matches `origin/next` byte for byte: 66 cases with the real Kokoro model, and the effect chain with stand-ins for the model, denoiser and pitch helper.
- The page was driven in Chromium against the real service code: real Kokoro, and the same stand-ins for Jarvis.
- An independent agent reviewed the service and found one serious defect: a bad saved setting put every sentence on the fallback voice. Fixed, with tests.

## Not tested

- The Swift pitch helper has not been compiled or run.
- Jarvis has not been heard with any changed setting: no Mac, MLX model or denoiser run.
- Safari.
- A failure after a sentence has started still cuts that sentence short.
- A noise-cleanup slider was left out: the denoiser could not be measured in the cloud.

## Rollback

Press Reset to original, or delete `models/tuning.json` and restart the service. Reverting the code needs a restart of `com.mortimer.speech`: a deploy does not restart it.

## Next actor

- larry: merge #569, run the Mac script (`try`), paste the report back, then decide on merging. After deploying, run its `after-deploy` step.
- claude: narrow any slider range that fails the Mac check.
