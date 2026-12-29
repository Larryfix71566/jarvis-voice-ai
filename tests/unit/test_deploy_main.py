"""scripts/deploy_main.sh (DEPLOY-MAIN): human-only, and safe to run from the
checkout it replaces.

It moved into the repo from the git-ignored closure-checks/DEPLOY-MAIN.sh on
2026-09-26 (Larry's decision of 2026-09-25), because Mortimer names it after
every merge. Phase C checks production out at the target. When the script is
run from production, that replaces the running file, and bash reads a script
as it goes. The script is one function called on its last line, so bash has
parsed all of it before anything runs. These tests replace the file mid-run
and check that the new bytes are never executed. The control test shows the
same replacement does hijack a plain script.
"""

from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jarvis.selfedit.allowlist import DENIED, Allowlist

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "deploy_main.sh"
SERVICE_HEALTH = REPO_ROOT / "scripts" / "service_health.py"
BASH = shutil.which("bash")

# What the checkout "replaces" the script with: blank lines past any offset
# bash could have reached in the original, then a line that must never run.
REPLACEMENT = "\n" * 65536 + "echo INJECTED; exit 7\n"

# A stand-in git. `fetch` replaces $DEPLOY_SCRIPT, as the phase C checkout
# would, and succeeds; rev-parse and log answer; merge-base says the target
# lacks #80, which is the script's first refusal after the fetch.
FAKE_GIT = """#!/bin/sh
case " $* " in
  *" fetch "*) printf '%s' "$REPLACEMENT" > "$DEPLOY_SCRIPT"; exit 0;;
  *" rev-parse "*) echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; exit 0;;
  *" log "*) echo "origin/main: aaaaaaa 09-26 00:00 stand-in"; exit 0;;
  *" merge-base "*) exit 1;;
esac
exit 0
"""


def _run(script: Path, tmp_path: Path) -> subprocess.CompletedProcess:
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    git = fake / "git"
    git.write_text(FAKE_GIT)
    git.chmod(git.stat().st_mode | stat.S_IEXEC)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {"HOME": str(home), "PATH": f"{fake}{os.pathsep}/usr/bin{os.pathsep}/bin",
           "DEPLOY_SCRIPT": str(script), "REPLACEMENT": REPLACEMENT,
           "LANG": "C", "TMPDIR": str(tmp_path)}
    return subprocess.run([BASH, str(script)], env=env, capture_output=True,
                          text=True, timeout=60)


def test_deploy_main_is_human_only() -> None:
    allowlist = Allowlist.load(REPO_ROOT / "config" / "self_edit_allowlist.json")
    assert allowlist.tier("scripts/deploy_main.sh") == DENIED


def test_service_health_is_human_only() -> None:
    allowlist = Allowlist.load(REPO_ROOT / "config" / "self_edit_allowlist.json")
    assert allowlist.tier("scripts/service_health.py") == DENIED


def test_phase_d_does_not_curl_the_sidecar_or_bot_directly() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'hcode http://127.0.0.1:7861' not in source
    assert 'hcode http://127.0.0.1:7860' not in source
    assert 'scripts/service_health.py admin' in source
    assert 'scripts/service_health.py bot' in source


def test_service_health_prints_only_status_codes_against_local_stub(tmp_path: Path) -> None:
    import http.server
    import threading

    received: list[tuple[str, str | None]] = []
    token = "jvt_local-test-token"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            received.append((self.path, self.headers.get("Authorization")))
            if getattr(server, "redirect_mode", False):
                code = 307
                self.send_response(code)
                self.send_header("Location", "http://external.invalid/should-not-follow")
                self.end_headers()
                return
            code = 200 if self.headers.get("Authorization") == f"Bearer {token}" else 401
            self.send_response(code)
            self.end_headers()

        def log_message(self, _format: str, *args) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.redirect_mode = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        env = {
            "HOME": str(tmp_path),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONPATH": str(REPO_ROOT),
            "JARVIS_VAULT_ENABLED": "false",
            "JARVIS_ADMIN_PORT": str(server.server_port),
            "JARVIS_SERVICE_TOKEN": token,
            # A misconfigured ambient proxy must not receive the token or
            # prevent direct loopback checks.
            "HTTP_PROXY": "http://127.0.0.1:1",
            "http_proxy": "http://127.0.0.1:1",
            "ALL_PROXY": "http://127.0.0.1:1",
            "all_proxy": "http://127.0.0.1:1",
        }
        result = subprocess.run(
            [sys.executable, str(SERVICE_HEALTH), "admin"],
            env=env, capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == 0
        assert result.stdout == "200\n"
        assert result.stderr == ""
        assert token not in result.stdout + result.stderr
        assert received == [("/api/health", f"Bearer {token}")]

        server.redirect_mode = True
        result = subprocess.run(
            [sys.executable, str(SERVICE_HEALTH), "admin"],
            env=env, capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == 0
        assert result.stdout == "307\n"
        assert result.stderr == ""
        assert token not in result.stdout + result.stderr
        assert received[-1] == ("/api/health", f"Bearer {token}")
        assert len(received) == 2, "the 307 Location must not be followed"

        env.pop("JARVIS_SERVICE_TOKEN")
        server.redirect_mode = False
        result = subprocess.run(
            [sys.executable, str(SERVICE_HEALTH), "admin"],
            env=env, capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == 0
        assert result.stdout == "401\n"
        assert result.stderr == ""
        assert received[-1] == ("/api/health", None)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_deploy_main_parses() -> None:
    result = subprocess.run([BASH, "-n", str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_a_replaced_plain_script_runs_the_new_bytes(tmp_path: Path) -> None:
    # Control: without the function, the replacement is what bash runs next.
    script = tmp_path / "plain.sh"
    script.write_text("#!/bin/bash\ngit fetch -q origin\necho AFTER\n")
    result = _run(script, tmp_path)
    assert "INJECTED" in result.stdout
    assert "AFTER" not in result.stdout
    assert result.returncode == 7


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_deploy_main_never_runs_the_file_that_replaced_it(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout" / "scripts"
    checkout.mkdir(parents=True)
    script = checkout / "deploy_main.sh"
    shutil.copyfile(SCRIPT, script)
    result = _run(script, tmp_path)
    assert script.read_text() == REPLACEMENT  # the file really was replaced mid-run
    assert "INJECTED" not in result.stdout
    assert "STOPPED: origin/main does not contain #80 (88b206f)" in result.stdout
    assert result.returncode == 1
    # The log goes beside the rollback snapshots, not into the checkout.
    logs = list((tmp_path / "home" / "MortimerRollback" / "logs").glob("deploy-main-*.log"))
    assert len(logs) == 1
    # Bash exits before its process-substitution tee child is guaranteed to
    # flush the last bytes to disk. Wait briefly for the log receipt.
    for _ in range(100):
        if "STOPPED: origin/main does not contain #80" in logs[0].read_text():
            break
        time.sleep(0.01)
    assert "STOPPED: origin/main does not contain #80" in logs[0].read_text()
    assert not (tmp_path / "checkout" / "closure-checks").exists()


def _generated_legacy_rollback(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Render the actual non-held ROLLBACK.sh heredoc into a disposable fixture."""
    source = SCRIPT.read_text(encoding="utf-8")
    opener = '  cat > "$RB/ROLLBACK.sh" <<RBEOF\n'
    assert source.count(opener) == 1
    template = source.split(opener, 1)[1].split("\nRBEOF", 1)[0]
    home = tmp_path / "home"
    checkout = tmp_path / "checkout"
    rollback_dir = home / "MortimerRollback" / "fixture"
    checkout.mkdir()
    rollback_dir.mkdir(parents=True)
    wrapper = tmp_path / "render.sh"
    rollback_script = rollback_dir / "ROLLBACK.sh"
    wrapper.write_text(
        "#!/bin/bash\nset -euo pipefail\n"
        f"C={shlex.quote(str(checkout))}\n"
        f"RB={shlex.quote(str(rollback_dir))}\n"
        "PRIOR=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"
        # test_deploy_faults.py runs the real ones
        'restore_files() { printf "%s\\n" "restore_files $*" >> "$CALL_LOG"; }\nswap_names() { :; }\n'
        'restart_services() { echo restart_services >> "$CALL_LOG"; }\ninventory() { :; }\n'
        'take_lease() { echo take_lease >> "$CALL_LOG"; }\nARCSUM=arc\nAPPID=app\n'
        f"RBROOT={shlex.quote(str(home / 'MortimerRollback'))}\n"
        f"UNFINISHED={shlex.quote(str(rollback_dir / 'unfinished-install'))}\n"
        'SERVICES="bot admin"\nUIDN=4242\nSHORT=fixture\nTS=fixture\n'
        f"cat > {shlex.quote(str(rollback_script))} <<RBEOF\n"
        f"{template}\nRBEOF\n"
    )
    rendered = subprocess.run([BASH, str(wrapper)], capture_output=True, text=True, timeout=10)
    assert rendered.returncode == 0, rendered.stderr
    return rollback_script, checkout, rollback_dir


def _fake_rollback_commands(tmp_path: Path) -> tuple[Path, Path]:
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    call_log = tmp_path / "calls.log"
    for name in ("osascript", "sleep", "pkill", "git", "tar", "rm", "ditto", "launchctl", "open"):
        command = fake_bin / name
        command.write_text('#!/bin/sh\nprintf "%s\\n" "' + name + ' $*" >> "$CALL_LOG"\nexit 0\n')
        command.chmod(command.stat().st_mode | stat.S_IEXEC)
    return fake_bin, call_log


def _seed_rollback_state(checkout: Path, rollback_dir: Path) -> dict[str, bytes]:
    files = {
        checkout / "data" / "jarvis.db": b"current-db",
        checkout / "data" / "jarvis.db-wal": b"current-wal",
        checkout / "data" / "jarvis.db-shm": b"current-shm",
        checkout / "macos" / "MortimerHost" / ".build" / "MortimerHost.app" / "Contents" / "Info.plist": b"current-app",
        rollback_dir / "jarvis.db": b"snapshot-db",
    }
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return files


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
@pytest.mark.parametrize("args", [
    ("--restore-db",),
    ("unsupported",),
    ("--restore-db", "unsupported"),
    ("unsupported", "--restore-db"),
    ("unsupported", "middle", "--restore-db"),
    ("unsupported", "--restore-db", "after"),
    ("",),
    ("--",),
])
def test_generated_legacy_rollback_rejects_every_argument_before_effects(
    tmp_path: Path, args: tuple[str, ...]
) -> None:
    rollback_script, checkout, rollback_dir = _generated_legacy_rollback(tmp_path)
    state = _seed_rollback_state(checkout, rollback_dir)
    fake_bin, call_log = _fake_rollback_commands(tmp_path)
    before = {path: path.read_bytes() for path in state}
    env = {"HOME": str(tmp_path / "home"), "PATH": f"{fake_bin}{os.pathsep}/usr/bin:/bin",
           "CALL_LOG": str(call_log), "LANG": "C"}

    result = subprocess.run([BASH, str(rollback_script), *args], env=env,
                            capture_output=True, text=True, timeout=10)

    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr == "rollback accepts no arguments\n"
    assert not call_log.exists(), "argument refusal must precede every external side effect"
    assert {path: path.read_bytes() for path in state} == before


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_generated_legacy_rollback_preserves_no_argument_code_app_path(tmp_path: Path) -> None:
    rollback_script, checkout, rollback_dir = _generated_legacy_rollback(tmp_path)
    _seed_rollback_state(checkout, rollback_dir)
    fake_bin, call_log = _fake_rollback_commands(tmp_path)
    env = {"HOME": str(tmp_path / "home"), "PATH": f"{fake_bin}{os.pathsep}/usr/bin:/bin",
           "CALL_LOG": str(call_log), "LANG": "C"}

    result = subprocess.run([BASH, str(rollback_script)], env=env,
                            capture_output=True, text=True, timeout=10)

    assert result.returncode == 0
    assert result.stderr == ""
    assert call_log.read_text().splitlines() == [
        "take_lease",
        "osascript -e tell application id \"com.mortimer.host\" to quit",
        "sleep 3",
        "pkill -x MortimerHost",
        f"restore_files {checkout} {rollback_dir} " + "a" * 40 + " arc app",
        "restart_services",
        "sleep 8",
        "open " + str(checkout) + "/macos/MortimerHost/.build/MortimerHost.app",
        f"rm -f {rollback_dir}/unfinished-install",   # last: only a finished rollback clears it
        f"rm -f {tmp_path}/home/MortimerRollback/.held-deploy.lock/owner.json",
    ]


def _swift_gate_harness(tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    source = SCRIPT.read_text()
    function = source.split('  swift_gate() {', 1)[1].split('  echo "JarvisKit:"', 1)[0]
    script = tmp_path / "gate.sh"
    script.write_text(
        'set -uo pipefail\nV="$FIXTURE"; LOGD="$FIXTURE"; TS=fixture; ERR_RE="(^|: )error: "\n'
        'die() { echo "STOPPED: $*"; exit 1; }\n'
        'swift_gate() {' + function + '\nswift_gate package native\necho AFTER_GATE\n'
    )
    (tmp_path / "package").mkdir()
    fake = tmp_path / "bin"
    fake.mkdir()
    swift = fake / "swift"
    swift.write_text('#!/bin/sh\nprintf "%s\\n" "$TALLY"\n'
                     'if [ "${WAIT_FOR_PERMIT:-}" = 1 ]; then\n'
                     '  while [ ! -f "$FIXTURE/permit" ]; do sleep .05; done\nfi\n'
                     'exit "$SWIFT_STATUS"\n')
    swift.chmod(0o700)
    env = {"HOME": str(tmp_path), "FIXTURE": str(tmp_path),
           "PATH": str(fake) + os.pathsep + "/usr/bin:/bin", "LANG": "C",
           "TALLY": "Executed 2 tests, with 0 failures", "SWIFT_STATUS": "0"}
    return script, env, tmp_path / "deploy-native-fixture.txt"


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
@pytest.mark.parametrize("status,tally,accepted", [
    (1, "Executed 2 tests, with 0 failures", False),
    (143, "Executed 2 tests, with 0 failures", False),
    (0, "Executed 2 tests, with 0 failures", True),
    (0, "no final tally", False),
    (0, "Executed 2 tests, with 1 failures", False),
])
def test_swift_gate_requires_exit_success_and_final_tally(tmp_path, status, tally, accepted):
    script, env, log = _swift_gate_harness(tmp_path)
    env.update(SWIFT_STATUS=str(status), TALLY=tally)
    result = subprocess.run([BASH, str(script)], env=env, capture_output=True, text=True, timeout=10)
    assert (result.returncode == 0) is accepted
    assert ("AFTER_GATE" in result.stdout) is accepted
    assert tally in log.read_text()


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_swift_gate_preserves_log_while_process_is_still_running(tmp_path):
    script, env, log = _swift_gate_harness(tmp_path)
    env["WAIT_FOR_PERMIT"] = "1"
    proc = subprocess.Popen([BASH, str(script)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    visible = False
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if log.exists() and "Executed 2 tests" in log.read_text():
                visible = True
                break
            time.sleep(.05)
        assert proc.poll() is None, "synthetic child must remain blocked until permitted"
    finally:
        (tmp_path / "permit").touch()
        stdout, stderr = proc.communicate(timeout=10)
    assert visible, "native diagnostics must be durable while a process is stalled"
    assert proc.returncode == 0, stderr
    assert "AFTER_GATE" in stdout


@pytest.mark.parametrize("early", [
    "Test Case 'phone' skipped (0.001 seconds).",
    "Executed 28 tests, with 4 tests skipped and 0 failures",
    "Executed 1 test, with 1 test skipped and 0 failures",
    "Executed 10 tests, with 1 failure",
    "Test Suite 'PhoneRemoteAuthorityTests.xctest' failed",
])
def test_swift_gate_rejects_earlier_incomplete_suite(tmp_path, early):
    script, env, _ = _swift_gate_harness(tmp_path)
    env["TALLY"] = early + "\nExecuted 810 tests, with 0 failures"
    result = subprocess.run([BASH, str(script)], env=env, capture_output=True, timeout=10)
    assert result.returncode and b"AFTER_GATE" not in result.stdout


@pytest.mark.parametrize("phone", [True, False])
def test_host_tally_requires_both_test_bundles(tmp_path, phone):
    script, env, _ = _swift_gate_harness(tmp_path)
    script.write_text(script.read_text().replace("swift_gate package native", "swift_gate package mortimerhost"))
    bundles = ["MortimerHost"] if not phone else ["PhoneRemoteAuthority", "MortimerHost"]
    env["TALLY"] = "\n".join(
        f"Test Suite '{name}Tests.xctest' passed at 00:00.\n Executed 12 tests, with 0 failures"
        for name in bundles)
    result = subprocess.run([BASH, str(script)], env=env, capture_output=True, timeout=10)
    assert (result.returncode == 0) == phone


HEARING_CASE = ("Test Case '-[JarvisKitTests.NativeAudioTransportTests testSyntheticHearingLoopback]'"
                " passed (13.022 seconds).")
HEARING_EVENTS = "PASS ready public private revoked typed"
JARVISKIT_TALLY = ("Test Suite 'JarvisKitTests.xctest' passed at 00:00.\n"
                   " Executed 278 tests, with 0 failures (0 unexpected)")


def _jarviskit_harness(tmp_path):
    """The real gate and hearing_suite function, with a stand-in for the harness's Python."""
    script, env, _ = _swift_gate_harness(tmp_path)
    source = SCRIPT.read_text()
    suite = "hearing_suite() {" + source.split("  hearing_suite() {", 1)[1].split("  swift_gate() {", 1)[0]
    python = tmp_path / "bin/python"
    python.write_text('#!/bin/sh\nenv > "$FIXTURE_DIR/child-env"\npwd > "$FIXTURE_DIR/child-cwd"\n'
                      'printf "%s\\n" "$@" > "$FIXTURE_DIR/child-args"\ncat "$FIXTURE_DIR/tally"\n'
                      'exit "$(cat "$FIXTURE_DIR/status")"\n')
    python.chmod(0o700)
    setup = (f'CLEAN_ENV=(env -i PATH=/usr/bin:/bin FIXTURE_DIR="{tmp_path}")\n'
             f'PY="{python}"; OWNER=owner; RUN="{tmp_path}"; HEARING_ASSETS=/fixture/hearing\n')
    text = script.read_text().replace("swift_gate package native", "swift_gate macos/JarvisKit jarviskit")
    script.write_text(text.replace("swift_gate() {", setup + suite + "swift_gate() {", 1))
    (tmp_path / "status").write_text("0")
    return script, env


@pytest.mark.parametrize("lines,status,accepted", [
    ([HEARING_CASE, JARVISKIT_TALLY, HEARING_EVENTS], 0, True),
    ([HEARING_CASE, JARVISKIT_TALLY, HEARING_EVENTS], 1, False),
    ([JARVISKIT_TALLY, HEARING_EVENTS], 0, False),
    ([HEARING_CASE, JARVISKIT_TALLY], 0, False),
    ([HEARING_CASE, HEARING_EVENTS], 0, False),
    ([HEARING_CASE, HEARING_CASE, JARVISKIT_TALLY, HEARING_EVENTS], 0, False),
    ([HEARING_CASE, JARVISKIT_TALLY, "PASS ready public private revoked"], 0, False),
    ([HEARING_CASE.replace(" passed ", " skipped "), JARVISKIT_TALLY, HEARING_EVENTS], 0, False),
    ([HEARING_CASE, JARVISKIT_TALLY.replace("with 0", "with 1 test skipped and 0"), HEARING_EVENTS], 0, False),
    ([HEARING_CASE, "Test Case 'other' skipped (0.001 seconds).", JARVISKIT_TALLY, HEARING_EVENTS], 0, False),
])
def test_jarviskit_requires_the_completed_hearing_loopback(tmp_path, lines, status, accepted):
    script, env = _jarviskit_harness(tmp_path)
    (tmp_path / "tally").write_text("\n".join(lines) + "\n")
    (tmp_path / "status").write_text(str(status))
    result = subprocess.run([BASH, str(script)], env=env, capture_output=True, text=True, timeout=10)
    assert ("AFTER_GATE" in result.stdout) is accepted, result.stdout + result.stderr
    assert (result.returncode == 0) is accepted


def test_hearing_suite_runs_all_of_jarviskit_without_ambient_settings(tmp_path):
    script, env = _jarviskit_harness(tmp_path)
    (tmp_path / "tally").write_text("\n".join([HEARING_CASE, JARVISKIT_TALLY, HEARING_EVENTS]) + "\n")
    env.update(DEEPGRAM_API_KEY="never-inherit", JARVIS_STT_PROVIDER="never-inherit",
               HEARING_TEST_ASSETS="never-inherit")
    result = subprocess.run([BASH, str(script)], env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    child = (tmp_path / "child-env").read_text()
    assert "never-inherit" not in child and "JARVIS_STT_PROVIDER" not in child
    assert f"JARVIS_VAULT_PATH={tmp_path}/unavailable.vault" in child
    assert (tmp_path / "child-args").read_text().split() == [
        "-B", "-m", "tests.evals.local_hearing_loopback", "/fixture/hearing", "--suite"]
    assert (tmp_path / "child-cwd").read_text().strip() == str(tmp_path)


@pytest.mark.parametrize("case,accepted", [
    ("unset", False), ("relative", False), ("missing", False), ("no-python", False), ("complete", True)])
def test_hearing_assets_are_checked_before_any_build(tmp_path, case, accepted):
    source = SCRIPT.read_text()
    check = source.split('  HEARING_ASSETS="${HEARING_TEST_ASSETS:-}"\n', 1)[1].split("  # A unique directory", 1)[0]
    assets = tmp_path / "assets"
    if case in ("no-python", "complete"):
        (assets / "nano").mkdir(parents=True)
    if case == "complete":
        (assets / "nano-env/bin").mkdir(parents=True)
        (assets / "nano-env/bin/python").write_text("#!/bin/sh\n")
        (assets / "nano-env/bin/python").chmod(0o700)
    env = {"PATH": "/usr/bin:/bin"}
    if case != "unset":
        env["HEARING_TEST_ASSETS"] = "assets" if case == "relative" else str(assets)
    script = tmp_path / "check.sh"
    script.write_text('set -uo pipefail\ndie() { echo "STOPPED: $*"; exit 1; }\n'
                      'HEARING_ASSETS="${HEARING_TEST_ASSETS:-}"\n' + check + "echo READY\n")
    result = subprocess.run([BASH, str(script)], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert (result.returncode == 0 and "READY" in result.stdout) is accepted, result.stdout


def test_competing_deployment_refused_before_git_or_shared_log(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    fake = tmp_path / "bin"
    fake.mkdir()
    git = fake / "git"
    git.write_text('#!/bin/sh\necho fetch >> "$HOME/events"\n'
                   'while [ ! -f "$HOME/release" ]; do sleep .05; done\nexit 1\n')
    git.chmod(0o700)
    env = {"HOME": str(home), "PATH": f"{fake}:/usr/bin:/bin"}
    cmd = [BASH, str(SCRIPT)]
    root = home / "MortimerRollback"
    old = root / "deploy-verify-abcdef0"
    old.mkdir(parents=True)
    (old / "work").write_text("preserve")
    first = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 8
        while not (home / "events").exists() and time.monotonic() < deadline:
            time.sleep(.05)
        assert first.poll() is None
        for args in ([], ["--install-held", "--approval-receipt", "fixture"]):
            second = subprocess.run(cmd + args, env=env, capture_output=True, timeout=5)
            assert second.returncode != 0 and b"lease" in second.stderr
        assert (home / "events").read_text() == "fetch\n"
        assert len(list((root / "logs").glob("deploy-main-*.log"))) == 1
        assert (root / ".held-deploy.lock/owner.json").exists()
    finally:
        (home / "release").touch()
        first.communicate(timeout=10)
    assert first.returncode != 0
    assert not (root / ".held-deploy.lock").exists()
    assert (old / "work").read_text() == "preserve"


def test_reuse_never_promotes_legacy_skipped_log(tmp_path):
    logs = tmp_path / "MortimerRollback/logs"
    logs.mkdir(parents=True)
    (logs / "deploy-main-old.log").write_text(
        "origin/main: abcdef0\nExecuted 1 tests, with 0 failures\n"
        "Executed 3 tests, with 1 tests skipped and 0 failures\n2 passed, 7 skipped\n")
    result = subprocess.run([BASH, str(SCRIPT), "--reuse-verification"],
                            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
                            capture_output=True, timeout=5)
    assert result.returncode == 2 and b"fresh verification" in result.stderr
    assert len(list(logs.iterdir())) == 1


NO_RUNTIME = "STOPPED: production venv python missing"   # the first stop after the target step


def _target_fixture(tmp_path: Path, installed: str) -> tuple[dict[str, str], dict[str, str], Path]:
    """A real origin with main, next and an unmerged branch, plus a production clone."""
    real = shutil.which("git")
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "LANG": "C", "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

    def git(where: Path, *args: str) -> str:
        return subprocess.run([real, "-C", str(where), *args], env=env, check=True,
                              capture_output=True, text=True).stdout.strip()

    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    commits = {}
    for name, branch, start in (("base", "main", None), ("old", "next", "main"), ("mid", "next", None),
                                ("tip", "next", None), ("side", "side", "next"), ("main", "main", None)):
        if start:
            git(origin, "checkout", "-q", "-b", branch, start)
        elif name != "base":
            git(origin, "checkout", "-q", branch)
        git(origin, "commit", "-q", "--allow-empty", "-m", name)
        commits[name] = git(origin, "rev-parse", "HEAD")
    checkout = tmp_path / "checkout"
    production = home / "jarvis-voice-ai-clean"
    for clone in (checkout, production):
        git(tmp_path, "clone", "-q", str(origin), str(clone))
    git(production, "checkout", "-q", "--detach", commits[installed])
    (checkout / "scripts").mkdir()
    script = checkout / "scripts" / "deploy_main.sh"
    shutil.copyfile(SCRIPT, script)
    # Real git, except for #80, a commit only this repository has.
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text(f'#!/bin/sh\ncase " $* " in *" 88b206f "*) exit 0;; esac\nexec {shlex.quote(real)} "$@"\n')
    (fake / "git").chmod(0o700)
    env["PATH"] = f"{fake}:/usr/bin:/bin"
    return commits, env, script


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
@pytest.mark.parametrize("installed,target,label,stop", [
    ("old", "mid", "origin/next", NO_RUNTIME),       # not the tip: the pin holds when next moves
    ("old", "tip", "origin/next", NO_RUNTIME),
    ("mid", "mid", "origin/next", NO_RUNTIME),       # the installed build again
    ("base", None, "origin/main", NO_RUNTIME),
    ("old", "side", None, "is not on origin/next"),
    ("base", "main", None, "is not on origin/next"),
    ("old", "missing", None, "no such commit"),
    ("mid", "old", "origin/next", "does not contain the installed build"),
    ("mid", None, "origin/main", "does not contain the installed build"),
])
def test_target_step_accepts_only_a_commit_that_keeps_installed_work(
        tmp_path, installed, target, label, stop):
    commits, env, script = _target_fixture(tmp_path, installed)
    commits["missing"] = "1" * 40
    args = ["--next", commits[target]] if target else []
    result = subprocess.run([BASH, str(script), *args], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1
    assert stop in result.stdout, result.stdout + result.stderr
    if label:
        assert f"{label}: {commits[target or 'main'][:7]}" in result.stdout
    head = subprocess.run(["git", "-C", str(tmp_path / "home/jarvis-voice-ai-clean"), "rev-parse", "HEAD"],
                          env=env, capture_output=True, text=True).stdout.strip()
    assert head == commits[installed]
    assert not (tmp_path / "home/MortimerRollback/.held-deploy.lock").exists()


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
@pytest.mark.parametrize("args", [
    ("--next",),
    ("--next", ""),
    ("--next", "e4588686"),
    ("--next", "next"),
    ("--next", "A" * 40),
    ("--next", "a" * 40, "--next", "a" * 40),
    ("--next", "a" * 40, "--install-held", "--approval-receipt", "fixture"),
    ("--next", "a" * 40, "--rollback-held", "fixture"),
    ("--next", "a" * 40, "--restore-local", "fixture", "costs"),
])
def test_next_refuses_bad_arguments_before_any_effect(tmp_path, args):
    result = subprocess.run([BASH, str(SCRIPT), *args], env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert list(tmp_path.iterdir()) == []
