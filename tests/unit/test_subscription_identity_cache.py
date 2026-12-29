"""The CLI identity check runs once, and again whenever the CLI's file changes.

The CLI is a small real script, so the subprocess, the stat and the hash are
real; only its reported version is synthetic.
"""
import json
import os
from pathlib import Path
import time

import pytest

from jarvis import subscription_tools as T
from jarvis.subscription import SubscriptionCapabilityError

GOOD = "2.1.291 (Claude Code)"
OTHER = "2.1.290 (Claude Code)"


class FakeCli:
    def __init__(self, folder: Path):
        self.runs = folder / "runs"
        self.path = folder / "claude"

    def install(self, version: str, *, code: int = 0, path: Path | None = None) -> None:
        target = path or self.path
        if target.exists():
            time.sleep(0.02)  # Past the file system's clock tick, so the change shows.
        target.write_text(f'#!/bin/sh\necho run >> "{self.runs}"\necho "{version}"\nexit {code}\n')
        target.chmod(0o755)

    @property
    def count(self) -> int:
        return len(self.runs.read_text().splitlines()) if self.runs.exists() else 0


@pytest.fixture
def cli(tmp_path, monkeypatch):
    fake = FakeCli(tmp_path)
    fake.install(GOOD)
    monkeypatch.setattr(T, "_identity_cache", None)
    monkeypatch.setattr(T, "provider_command", lambda _provider: str(fake.path))
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps({}))
    monkeypatch.setenv(T.TOOLS_ENABLED_ENV, "1")
    monkeypatch.setenv(T.TOOL_CAPABILITY_RECEIPT_ENV, str(receipt))
    # Receipt matching has its own tests; here it must only see the identity.
    monkeypatch.setattr(T, "_receipt_matches", lambda _receipt, identity, *_a, **_k:
                        identity["version"] in T.CLAUDE_NATIVE_VERSIONS)
    return fake


def validate():
    return T._validate_native_receipt("model", ["fixture"], ())


def test_many_validations_start_one_process_and_return_the_whole_identity(cli):
    first = validate()
    assert first == {"path": str(cli.path.resolve()), "version": GOOD,
                     "sha256": T._file_digest(cli.path)}
    assert [validate() for _ in range(20)] == [first] * 20
    assert cli.count == 1


def test_a_caller_cannot_change_the_kept_identity(cli):
    expected = dict(validate())
    validate().clear()
    validate()["version"] = "changed"
    assert validate() == expected
    assert cli.count == 1


def test_an_updated_cli_is_checked_again(cli):
    before = validate()
    cli.install(OTHER)
    after = validate()
    assert cli.count == 2
    assert after["version"] == OTHER and after["sha256"] != before["sha256"]


def test_an_update_to_an_unverified_version_is_refused_every_time(cli):
    validate()
    cli.install("2.1.292 (Claude Code)")
    for _ in range(2):
        with pytest.raises(SubscriptionCapabilityError, match="no verified contract"):
            validate()
    assert cli.count == 3


def test_a_rewrite_that_keeps_size_mtime_and_inode_is_still_seen(cli):
    validate()
    info = cli.path.stat()
    cli.install(OTHER)
    os.utime(cli.path, ns=(info.st_atime_ns, info.st_mtime_ns))
    now = cli.path.stat()
    assert (now.st_size, now.st_mtime_ns, now.st_ino) == (info.st_size, info.st_mtime_ns, info.st_ino)
    assert validate()["version"] == OTHER


def test_a_link_moved_to_another_install_is_checked_again(cli, tmp_path):
    # The native installer points one `claude` link at a versioned binary.
    old, new = tmp_path / "old", tmp_path / "new"
    cli.install(GOOD, path=old)
    cli.install(OTHER, path=new)
    cli.path.unlink()
    cli.path.symlink_to(old)
    assert validate()["path"] == str(old.resolve())
    cli.path.unlink()
    cli.path.symlink_to(new)
    assert validate() == {"path": str(new.resolve()), "version": OTHER,
                          "sha256": T._file_digest(new)}
    assert cli.count == 2


def test_a_failed_check_is_not_kept(cli, monkeypatch):
    # The file stays the same; only the outcome of running it changes.
    real_run = T.subprocess.run

    def timed_out(*args, **kwargs):
        raise T.subprocess.TimeoutExpired(args[0], 5)

    monkeypatch.setattr(T.subprocess, "run", timed_out)
    with pytest.raises(SubscriptionCapabilityError, match="could not be checked"):
        validate()
    monkeypatch.setattr(T.subprocess, "run", real_run)
    assert validate()["version"] == GOOD


def test_a_removed_cli_is_refused_after_a_good_check(cli):
    validate()
    cli.path.unlink()
    with pytest.raises(SubscriptionCapabilityError, match="unavailable"):
        validate()


def test_a_cli_replaced_during_the_check_is_not_kept(cli, monkeypatch):
    real = T.claude_tool_runtime_identity

    def replaced_after_reading():
        identity = real()
        cli.install(OTHER)
        return identity

    monkeypatch.setattr(T, "claude_tool_runtime_identity", replaced_after_reading)
    assert validate()["version"] == GOOD
    monkeypatch.setattr(T, "claude_tool_runtime_identity", real)
    assert validate()["version"] == OTHER


def test_a_link_moved_during_the_check_and_back_is_not_kept(cli, tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    cli.install(GOOD, path=old)
    cli.install(OTHER, path=new)

    def point_at(target):
        cli.path.unlink()
        cli.path.symlink_to(target)

    point_at(old)
    real = T.claude_tool_runtime_identity

    def moved_before_reading():
        point_at(new)
        return real()

    monkeypatch.setattr(T, "claude_tool_runtime_identity", moved_before_reading)
    assert validate()["version"] == OTHER
    monkeypatch.setattr(T, "claude_tool_runtime_identity", real)
    point_at(old)
    assert validate()["version"] == GOOD


def test_the_check_the_receipt_scripts_use_is_never_cached(cli):
    validate()
    for _ in range(3):
        T.claude_tool_runtime_identity()
    assert cli.count == 4
