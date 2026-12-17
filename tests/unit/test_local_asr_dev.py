"""Exercise the development runner's preconditions without loading MLX or a model."""
import errno
import hashlib
import socket
from unittest.mock import patch

import pytest

from tests.evals import local_asr_dev as probe


def test_model_requires_all_pinned_files(tmp_path, monkeypatch):
    pins = {}
    for name in probe.FILES:
        data = name.encode()
        (tmp_path / name).write_bytes(data)
        pins[name] = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(probe, "FILES", pins)
    assert probe.verified_model(tmp_path) == tmp_path
    (tmp_path / "weights.safetensors").write_bytes(b"wrong")
    with pytest.raises(ValueError, match="model digest mismatch"):
        probe.verified_model(tmp_path)
    (tmp_path / "weights.safetensors").unlink()
    with pytest.raises(FileNotFoundError):
        probe.verified_model(tmp_path)


@pytest.mark.parametrize("error", [None, errno.ECONNREFUSED, errno.ETIMEDOUT, errno.EPERM])
def test_network_precondition(error):
    failure = OSError(error, "probe") if error else None
    with patch.object(socket.socket, "connect", side_effect=failure):
        if error == errno.EPERM:
            probe.require_denied_network()
        else:
            with pytest.raises(RuntimeError, match="network denial"):
                probe.require_denied_network()


def test_silence_fixture_has_one_second_of_pcm(tmp_path):
    assert probe.development_audio("", tmp_path) == bytes(32000)


def test_normalization_preserves_word_changes_and_spoken_number_differences():
    assert probe.tokens("Good morning!") == probe.tokens("good morning.")
    assert probe.tokens("13") != probe.tokens("thirteen")
    assert probe.tokens("Mira Chen") != probe.tokens("Mira Chan")


@pytest.mark.parametrize(("expected", "actual", "errors"), [
    ("", "thank you", 2), ("hello", "", 1), ("one two", "one two", 0),
    ("set a timer", "set the timer", 1), ("read it now", "read now please", 2),
])
def test_word_errors(expected, actual, errors):
    assert probe.word_errors(probe.tokens(expected), probe.tokens(actual)) == errors
