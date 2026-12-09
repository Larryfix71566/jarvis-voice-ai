"""Run a host-authored WS-39 scenario in a disposable voice session.

Example (from the installed checkout):
  .venv/bin/python scripts/run_personality_trial.py --model claude-sonnet-5-5 --prepare-menu
  .venv/bin/python scripts/run_personality_trial.py --model claude-sonnet-5-5 --qualify
  .venv/bin/python scripts/run_personality_trial.py --model claude-sonnet-5-5 --scenario greeting --listen

--model pins the expected configured model; it never selects a different route.
--qualify uses the existing subscription capability verifier. No real Mortimer
tool is registered. Menu and receipt files contain capability metadata only.
"""
import argparse
import asyncio
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
# Only non-secret runtime settings can enter the isolated process.
SETTINGS = frozenset("""
JARVIS_PERSONALITY JARVIS_LLM_ACCESS_MODE JARVIS_MODEL_ROUTING_ENABLED
JARVIS_SUBSCRIPTION_TEXT_ENABLED JARVIS_SUBSCRIPTION_TOOLS_ENABLED
JARVIS_CLAUDE_SUBSCRIPTION_COMMAND JARVIS_VOICE_EFFORT JARVIS_VOICE_STREAMING_ENABLED
JARVIS_MODEL_PROFILE_VOICE_SUPERVISOR JARVIS_MODEL_ROUTE_VOICE_SUPERVISOR
JARVIS_REPLY_GUARD_MODE JARVIS_MODEL_PREFERENCES_ENABLED JARVIS_MODEL_ACCESS_CONFIG JARVIS_UPGRADE_MODELS
JARVIS_TTS_PROVIDER JARVIS_LOCAL_TTS_VOICE JARVIS_LOCAL_TTS_URL
""".split())


def configure(root, installation, receipts):
    from dotenv import dotenv_values
    # Do not load a dotenv into the process environment. Duplicate and quoted
    # assignments retain dotenv semantics. Unrelated values never go to a child.
    settings = dotenv_values(installation / ".env", interpolate=False)
    env = {key: os.environ[key] for key in ("HOME", "PATH", "USER", "LOGNAME", "LANG")
           if key in os.environ}
    for name in SETTINGS:
        value = os.environ.get(name, settings.get(name))
        if value is not None:
            env[name] = value
    db = Path(os.environ.get("JARVIS_DB_PATH") or settings.get("JARVIS_DB_PATH") or "data/jarvis.db")
    if not db.is_absolute():
        db = installation / db
    for name in ("JARVIS_MODEL_ACCESS_CONFIG", "JARVIS_UPGRADE_MODELS"):
        if env.get(name):
            env[name] = str(installation / env[name])
    env.update(PYTHON_DOTENV_DISABLED="1", JARVIS_DB_PATH=str(root / "session.db"),
               JARVIS_COSTS_DB=str(root / "costs.db"), JARVIS_VAULT_PATH=str(root / "unused.vault"),
               JARVIS_TOOL_MENU_DIR=str(root / "menus"), TMPDIR=str(root),
               JARVIS_SUBSCRIPTION_TOOL_CAPABILITY_RECEIPT=str(receipts),
               JARVIS_VOICE_PRESTART_ENABLED="0")
    os.environ.clear()
    os.environ.update(env)
    return db


def copy_voice_preference(source):
    """Carry only this workload's routing decision. Never open a writable production DB."""
    if os.environ.get("JARVIS_MODEL_PREFERENCES_ENABLED") == "0":
        return
    from jarvis.db import get_conn, run_migrations
    from contextlib import closing
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT profile,route,privacy FROM model_route_preferences "
                         "WHERE workload='voice_supervisor'").fetchone()
    if row:
        with closing(get_conn()) as target, target:
            run_migrations(target)
            target.execute("INSERT INTO model_route_preferences "
                           "(workload,profile,route,privacy,updated_at) VALUES "
                           "('voice_supervisor',?,?,?,CURRENT_TIMESTAMP)", row)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True)
    parser.add_argument("--installation", type=Path, default=ROOT,
                        help="checkout containing the installed settings and routing preference")
    parser.add_argument("--receipts", type=Path, default=Path.home() / "Library/Caches/Mortimer/ws39-trial")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare-menu", action="store_true")
    mode.add_argument("--qualify", action="store_true")
    mode.add_argument("--scenario", metavar="NAME")
    parser.add_argument("--formal", action="store_true", help="trial-only formal comparison")
    parser.add_argument("--listen", action="store_true", help="play replies using the installed local voice")
    args = parser.parse_args()
    if args.listen and not args.scenario:
        parser.error("--listen requires a scenario")
    receipts = args.receipts.resolve()
    install = args.installation.resolve()
    with tempfile.TemporaryDirectory(prefix="mortimer-personality-", dir="/tmp") as tmp:
        root = Path(tmp).resolve()
        source = configure(root, install, receipts)
        os.chdir(root)
        sys.path.insert(0, str(ROOT))
        from jarvis.bot.personality_trial import PersonalityTrial, SCENARIOS
        if args.scenario and args.scenario not in SCENARIOS:
            parser.error("choose a host-authored scenario: " + ", ".join(SCENARIOS))
        from jarvis.bot.pipeline import run_session
        from jarvis.bot import providers
        from scripts import tts_ab
        settings = SimpleNamespace(jarvis_tts_provider=os.environ.get("JARVIS_TTS_PROVIDER"),
                                   jarvis_local_tts_voice=os.environ.get("JARVIS_LOCAL_TTS_VOICE",
                                                                         providers.DEFAULT_LOCAL_TTS_VOICE),
                                   jarvis_local_tts_url=os.environ.get("JARVIS_LOCAL_TTS_URL"))
        providers.check_tts_settings(settings)
        voice = providers.initial_tts_voice(settings)
        url = providers.local_tts_url(settings)
        tts_ab.check_service_url(url, allow_remote=False)
        copy_voice_preference(source)
        personality = "formal" if args.formal else os.environ.get("JARVIS_PERSONALITY", "playful").strip().lower()
        trial = PersonalityTrial(args.scenario or "greeting", personality, root, args.model,
                                 menu_only=not args.scenario)
        asyncio.run(run_session(None, personality_trial=trial))
        print(f"Model {trial.model} | personality {personality} | local voice {voice}", flush=True)
        if not args.scenario:
            from scripts.verify_claude_tool_receipts import load_menu, accepted, prove
            menu_path, = (root / "menus").glob("*.json")
            menu = load_menu(menu_path)
            if accepted(receipts, menu):
                print("Exact trial menu verified.")
            elif args.qualify:
                receipts.mkdir(mode=0o700, parents=True, exist_ok=True)
                result = prove(menu, receipts, 90)
                if "receipt" not in result:
                    raise RuntimeError("trial menu qualification failed")
                print("Exact trial menu qualified.")
            else:
                print("Trial menu needs qualification. Run with --qualify before --scenario.")
            return
        for prompt, reply in zip(SCENARIOS[args.scenario], trial.replies, strict=True):
            print(f"Listener: {prompt}\nMortimer: {reply}", flush=True)
            if args.listen:
                pcm = tts_ab.synthesize(tts_ab.build_opener(), url, voice, reply, 20)
                wav = root / "trial.wav"
                wav.write_bytes(tts_ab.pcm_to_wav(pcm))
                subprocess.run(["/usr/bin/afplay", str(wav)], check=True, timeout=90)


if __name__ == "__main__":
    main()
