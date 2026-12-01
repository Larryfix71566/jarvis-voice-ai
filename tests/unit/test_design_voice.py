"""services/mortimer-speech/design_voice.py: stdlib subcommands and timing helpers."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("aiohttp")  # design_voice imports the service module for pick

DIR = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech"
spec = importlib.util.spec_from_file_location("design_voice_under_test", DIR / "design_voice.py")
dv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dv)


def test_prompt_fields_prints_matching_keys(tmp_path, capsys):
    f = tmp_path / "d.json"
    f.write_text(json.dumps({
        "voice_id": "x", "name": "Alice", "labels": {"accent": "british"},
        "settings": {"stability": 1}, "samples": [{"sample_prompt": "calm"}],
        "description": "warm"}))
    assert dv.main(["prompt-fields", "--details", str(f)]) == 0
    out = capsys.readouterr().out
    assert "name: Alice" in out and "description: warm" in out
    assert "samples[0].sample_prompt: calm" in out
    assert "stability" not in out and "voice_id" not in out


def test_prompt_fields_none_and_missing(tmp_path, capsys):
    f = tmp_path / "d.json"
    f.write_text(json.dumps({"a": 1}))
    assert dv.main(["prompt-fields", "--details", str(f)]) == 0
    assert "no description or prompt fields found" in capsys.readouterr().out
    assert dv.main(["prompt-fields", "--details", str(tmp_path / "gone.json")]) == 0
    assert "missing" in capsys.readouterr().out


def _takes(tmp_path):
    take = tmp_path / "take_2.wav"
    take.write_bytes(b"RIFFdata")
    tj = tmp_path / "takes.json"
    tj.write_text(json.dumps({"description": "a calm voice", "sentence": "Say this.",
                              "model": "m", "takes": [{"take": 2, "seed": 2}]}))
    return take, tj


def test_pick_writes_valid_voice_and_refuses_overwrite(tmp_path, capsys):
    take, tj = _takes(tmp_path)
    base = tmp_path / "designed"
    args = ["pick", "--take", str(take), "--takes-json", str(tj), "--name", "jarvis",
            "--out", str(base)]
    assert dv.main(args) == 0
    assert "OK" in capsys.readouterr().out
    meta = json.loads((base / "jarvis" / "voice.json").read_text())
    ms = dv._ms()
    assert meta["voice"] == "designed:jarvis" and meta["ref_text"] == "Say this."
    assert meta["model"] == ms.DESIGNED_MODEL_DEFAULT
    assert meta["designed_with"] == ms.VOICE_DESIGN_MODEL
    assert meta["description"] == "a calm voice"
    assert "designed:jarvis" in ms.discover_designed_voices(base)
    assert dv.main(args) == 2  # exists, no --force
    assert dv.main(args + ["--force"]) == 0


@pytest.mark.parametrize("name", ["Bad", "-x", "has space", "../up", "", "a" * 33])
def test_pick_rejects_bad_names(tmp_path, name):
    take, tj = _takes(tmp_path)
    rc = dv.main(["pick", "--take", str(take), "--takes-json", str(tj), f"--name={name}",
                  "--out", str(tmp_path / "o")])
    assert rc == 2
    assert not (tmp_path / "o").exists()


def test_rtf():
    assert dv.rtf(1.0, 2 * 24000) == pytest.approx(1.0)
    assert dv.rtf(0.5, 4 * 24000) == pytest.approx(0.25)
    assert dv.rtf(1.0, 0) == float("inf")


async def test_time_stream_with_fake_engine():
    import asyncio

    class Fake:
        async def stream(self, text, voice, speed):
            await asyncio.sleep(0.05)
            yield b"\x00\x00" * 2400
            await asyncio.sleep(0.05)
            yield b"\x00\x00" * 2400

    sink = []
    ttfa, total, n = await dv.time_stream(lambda: Fake().stream("x", "v", 1.0), sink)
    assert n == 9600 and len(sink) == 2
    assert 0.04 <= ttfa < total and total >= 0.09


async def test_time_stream_empty_stream_ttfa_is_total():
    async def empty():
        return
        yield b""

    ttfa, total, n = await dv.time_stream(empty)
    assert n == 0 and ttfa == total


def test_reference_sentence_is_neutral_and_sized():
    assert 30 <= len(dv.REFERENCE_SENTENCE.split()) <= 60
    assert len(dv.TEST_SENTENCES) == 8
    assert dv.KOKORO_RECORDED["opener_ttfa_s"] == 0.281
    assert str(DIR) in sys.path
