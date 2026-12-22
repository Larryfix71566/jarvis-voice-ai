"""The release harness must fail unless the native case really reached the server."""
import pytest

from tests.evals import local_hearing_loopback as harness


def test_suite_mode_runs_every_test_and_default_runs_only_the_hearing_case():
    assert "--filter" not in harness.swift_command(True)
    assert harness.swift_command(False)[:-2] == harness.swift_command(True)
    assert harness.swift_command(False)[-2:] == ["--filter", "testSyntheticHearingLoopback"]


@pytest.mark.parametrize("suite", [True, False])
@pytest.mark.parametrize("status", [0, 1])
async def test_swift_exit_alone_never_passes(tmp_path, monkeypatch, capsys, suite, status):
    swift = tmp_path / "swift"
    swift.write_text(f'#!/bin/sh\necho "$HEARING_TEST_PORT $HEARING_TEST_FIXTURES $*" > "{tmp_path}/call"\n'
                     f"exit {status}\n")
    swift.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    with pytest.raises(RuntimeError, match=r"loopback failed \[\]"):
        await harness.exercise(tmp_path, tmp_path, suite)
    port, fixtures, *command = (tmp_path / "call").read_text().split()
    assert int(port) > 0 and fixtures == str(tmp_path)
    assert command == harness.swift_command(suite)[1:]
    assert "PASS" not in capsys.readouterr().out
