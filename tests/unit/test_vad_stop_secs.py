"""WS-44 item F: JARVIS_VAD_STOP_SECS reaches the VAD; vad_stop TURN line."""

import pytest

pytest.importorskip("pydantic_settings")


def _settings(monkeypatch, value=None, **kw):
    from jarvis.config import Settings

    # Settings requires the speech keys; dummy values keep this test about
    # the stop window only (same approach as tests/unit/test_config.py).
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-deepgram")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-elevenlabs")
    monkeypatch.delenv("JARVIS_VAD_STOP_SECS", raising=False)
    if value is not None:
        monkeypatch.setenv("JARVIS_VAD_STOP_SECS", value)
    return Settings(_env_file=None, **kw)


def test_default_is_2_5(monkeypatch):
    assert _settings(monkeypatch).jarvis_vad_stop_secs == 2.5


def test_env_value_is_read(monkeypatch):
    assert _settings(monkeypatch, "1.2").jarvis_vad_stop_secs == 1.2


@pytest.mark.parametrize("bad", ["0.2", "0.0", "0.29", "5.1", "-1"])
def test_out_of_range_is_refused(monkeypatch, bad):
    with pytest.raises(Exception) as exc:
        _settings(monkeypatch, bad)
    assert "JARVIS_VAD_STOP_SECS" in str(exc.value)


def test_range_edges_accepted(monkeypatch):
    assert _settings(monkeypatch, "0.3").jarvis_vad_stop_secs == 0.3
    assert _settings(monkeypatch, "5.0").jarvis_vad_stop_secs == 5.0


def test_setting_reaches_the_vad_params(monkeypatch):
    pytest.importorskip("pipecat")
    from jarvis.bot.pipeline import vad_stop_secs

    assert vad_stop_secs(_settings(monkeypatch)) == 2.5
    assert vad_stop_secs(_settings(monkeypatch, "0.8")) == 0.8
    # A settings object without the field keeps today's behaviour.
    assert vad_stop_secs(object()) == 2.5


async def test_vad_stop_to_first_audio_line(capsys):
    pytest.importorskip("pipecat")
    import asyncio

    from pipecat.frames.frames import OutputAudioRawFrame, VADUserStoppedSpeakingFrame
    from pipecat.observers.base_observer import FramePushed
    from pipecat.processors.frame_processor import FrameDirection

    from jarvis.bot.transcript_log import TranscriptObserver

    observer = TranscriptObserver(session_id="s1")

    def pushed(frame):
        return FramePushed(source=None, destination=None, frame=frame,
                           direction=FrameDirection.DOWNSTREAM, timestamp=0)

    vad = VADUserStoppedSpeakingFrame(stop_secs=2.5)
    await observer.on_push_frame(pushed(vad))
    await observer.on_push_frame(pushed(vad))  # second hop, same frame
    await asyncio.sleep(0.05)
    audio = OutputAudioRawFrame(audio=b"\x00\x00", sample_rate=24000, num_channels=1)
    await observer.on_push_frame(pushed(audio))
    await observer.on_push_frame(pushed(audio))

    lines = [ln for ln in capsys.readouterr().out.splitlines()
             if ln.startswith("TURN vad_stop->first_audio")]
    assert len(lines) == 1
    ms = int(lines[0].rsplit("=", 1)[1].strip().removesuffix("ms"))
    assert 40 <= ms < 5000
