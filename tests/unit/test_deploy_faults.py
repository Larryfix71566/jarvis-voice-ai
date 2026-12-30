"""Fault injection for scripts/deploy_main.sh.

Each test runs the whole installer, on Linux or a Mac, against throwaway repositories, with
stand-ins for every Mac command. It shows what the script decides. It is not
evidence about macOS bash 3.2, real services, a real app or a real rollback.
DEPLOY_CANDIDATE=<file> runs the same faults against another version.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(os.environ.get("DEPLOY_CANDIDATE") or ROOT / "scripts/deploy_main.sh")
GIT = shutil.which("git")
APP = "macos/MortimerHost/.build/MortimerHost.app"
REPORT = "docs/acceptance/adaptive-interface/P2-latency.json"
SWIFT = "macos/MortimerHost/Sources"
pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("shasum")), reason="needs bash and shasum")

TALLY = "\n".join(f"Test Suite '{s}Tests.xctest' passed at 0\nExecuted 5 tests, with 0 failures" for s in
                  ("JarvisKit", "PhoneRemoteAuthority", "MortimerHost", "MortimerPhoneCore", "MortimerOrbRendering"))
FILES = {
    ".gitignore": ".venv/\nlogs/\n.env\n__pycache__/\ndata/*\nmacos/**/.build/\n",
    "jarvis/__init__.py": "", "jarvis/core.py": "old\n", "jarvis/same.py": "same\n", REPORT: "{}\n",
    "jarvis/gone.py": "old\n", "services/mortimer-speech/a.py": "old\n", f"{SWIFT}/App.swift": "old\n",
    "macos/JarvisKit/x": "", "ios/MortimerPhoneCore/x": "", "shared/MortimerOrbRendering/x": "",
    "scripts/deploy_verify.py": "", "scripts/service_health.py": "print(200)\n",
    "tests/__init__.py": "", "tests/evals/__init__.py": "",
    "tests/evals/local_hearing_loopback.py": "print('''" + TALLY.split("\nTest Suite 'Phone")[0] +
        "\nTest Case '-[JarvisKitTests.NativeAudioTransportTests testSyntheticHearingLoopback]' passed (1)\n"
        "PASS ready public private revoked typed''')\n",
    "macos/MortimerHost/scripts/bundle.sh":
        # Like the script before this correction: it deletes the app beside it first.
        'cd "$(dirname "$0")/.."; A="$PWD/.build/MortimerHost.app"; swift build -c "$1"\n[ -e "$FAULTS/build" ] && . "$FAULTS/build"\n'
        'rm -rf $A; mkdir -p $A/Contents; cp .build/debug/MortimerHost $A/Contents/Sources\n'
        'echo "$MORTIMER_SOURCE_REVISION" > $A/Contents/Info.plist\n[ ! -e "$FAULTS/build-fails" ]\n',
}
FAKES = {
    "swift": 'case "$*" in "build -c "*) mkdir -p .build/debug/WebRTC.framework; echo lib > .build/debug/WebRTC.framework/WebRTC;'
             ' (pwd; ls Sources) > .build/debug/MortimerHost;; *PhoneRemoteAuthorityOwner) mkdir -p .build/debug; printf "#!/bin/sh\\n" > .build/debug/PhoneRemoteAuthorityOwner;'
             ' chmod +x .build/debug/PhoneRemoteAuthorityOwner;; *) cat <<\'T\'\n' + TALLY + "\nT\n;; esac",
    "ditto": 'cp -a "$1" "$2"', "sleep": "", "osascript": 'rm -f "$FAULTS/../app-open"', "pkill": "exit 1", "curl": "printf 200",
    "open": 'touch "$FAULTS/../app-open"',
    "pgrep": '[ -e "$FAULTS/../app-open" ] && [ "$2" = MortimerHost ] && echo 99',
    "ps": 'echo "$PROD/' + APP + '/Contents/MacOS/MortimerHost"',
    "lsof": 'echo "n$PROD"',
    "launchctl": 'P="$FAULTS/../pid-${2##*/}"; case "$1" in kickstart) echo "$3" >> "$FAULTS/../restarted"; echo $((RANDOM + 100)) > "$FAULTS/../pid-${3##*/}";;'
                 ' print) echo "pid = $(cat "$P" 2>/dev/null || echo 42)";; esac',
    "PlistBuddy": 'sed -n -e "s/.*<key>MortimerSourceRevision<.key><string>\\(.*\\)<.string>.*/\\1/p" -e t -e "/^[0-9a-z]*$/p" "$3"',
    "codesign": "true", "security": "exit 1",
}


class Mac:
    def __init__(self, tmp: Path, bundle: str = FILES["macos/MortimerHost/scripts/bundle.sh"]):
        self.tmp, self.home, self.faults, self.bin = tmp, tmp / "home", tmp / "faults", tmp / "bin"
        self.prod = self.home / "jarvis-voice-ai-clean"
        for d in (self.home, self.faults, self.bin):
            d.mkdir()
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "C", "PROD": str(self.prod),
                    "FAULTS": str(self.faults), "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1",
                    "HEARING_TEST_ASSETS": str(tmp / "assets"),
                    **{f"GIT_{w}_{k}": v for w in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "t"), ("EMAIL", "t@example.invalid"))}}
        for name, body in FAKES.items():
            self.fake(name, f'[ -e "$FAULTS/{name}" ] && . "$FAULTS/{name}"\n{body}')
        self.fake("python3-sys", '[ -e "$FAULTS/python3-sys" ] && . "$FAULTS/python3-sys"\nexec /usr/bin/python3 "$@"')
        for name in ("git", "tar", "mv", "shasum"):
            self.fake(name, f'[ -e "$FAULTS/{name}" ] && . "$FAULTS/{name}"\nexec {shutil.which(name)} "$@"')
        (tmp / "assets/nano").mkdir(parents=True)
        (tmp / "assets/nano-env/bin").mkdir(parents=True)
        shutil.copy(self.bin / "sleep", tmp / "assets/nano-env/bin/python")
        origin = tmp / "origin"
        origin.mkdir()
        self.git(origin, "init", "-q", "-b", "main")
        self.write(origin, {**FILES, "macos/MortimerHost/scripts/bundle.sh": bundle})
        self.old = self.commit(origin)
        self.write(origin, {"jarvis/core.py": "new\n", "jarvis/added.py": "new\n", f"{SWIFT}/App.swift": "new\n",
                            "services/mortimer-speech/a.py": "new\n"})
        (origin / "jarvis/gone.py").unlink()
        self.new = self.commit(origin)
        self.git(origin, "branch", "next", self.new)
        self.git(origin, "checkout", "-q", "-b", "other", self.old)
        self.write(origin, {"jarvis/other.py": "other\n"})
        self.other = self.commit(origin)
        for clone in (self.prod, tmp / "clone"):
            self.git(tmp, "clone", "-q", str(origin), str(clone))
            self.git(clone, "checkout", "-q", "--detach", self.old)
        self.write(self.prod, {".env": "SETTING=old\n", f"{APP}/Contents/Info.plist": self.old + "\n", f"{APP}/Contents/Extra": "x", f"{APP}/Contents/MacOS/MortimerHost": "run\n"})
        (self.prod / APP / "Contents/MacOS/MortimerHost").chmod(0o755)
        (self.prod / APP / "Contents/Current").symlink_to("MacOS")
        (self.prod / ".venv/bin").mkdir(parents=True)
        (self.prod / ".venv/bin/python").write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
        (self.prod / ".venv/bin/python").chmod(0o755)
        (self.prod / "data").mkdir(exist_ok=True)
        with sqlite3.connect(self.prod / "data/jarvis.db") as db:
            for table in ("conversations", "memories", "memory_extraction_cursor"):
                db.execute(f"create table {table} (id integer)")
        text = SCRIPT.read_text()
        text = text.replace("88b206f", self.old).replace("/usr/libexec/PlistBuddy", "PlistBuddy").replace('PATH="/usr/bin:', f'PATH="{self.bin}:/usr/bin:').replace("/usr/bin/python3", f"{self.bin}/python3-sys")
        text = text.replace('PYTHONDONTWRITEBYTECODE=1)', f'PYTHONDONTWRITEBYTECODE=1 FAULTS={shlex.quote(str(self.faults))} PROD={shlex.quote(str(self.prod))})')
        self.script = tmp / "clone/scripts/deploy_main.sh"
        self.script.write_text(text)

    def fake(self, name: str, body: str) -> None:
        (self.bin / name).write_text(f"#!/bin/bash\n{body}\n")
        (self.bin / name).chmod(0o755)

    def git(self, where: Path, *args: str) -> str:
        return subprocess.run([GIT, "-C", str(where), *args], env={**self.env, "PATH": "/usr/bin:/bin"}, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, where: Path) -> str:
        self.git(where, "add", ".")
        self.git(where, "commit", "-q", "-m", "c")
        return self.git(where, "rev-parse", "HEAD")

    @staticmethod
    def write(root: Path, files: dict[str, str]) -> None:
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)

    def fault(self, name: str, body: str) -> None:
        (self.faults / name).write_text(body + "\n")

    def clear(self) -> None:
        for f in self.faults.iterdir():
            f.unlink()
        (self.tmp / "restarted").unlink(missing_ok=True)

    def start(self, **kw) -> subprocess.Popen:
        return subprocess.Popen(["bash", str(self.script), "--next", self.new], env=self.env, start_new_session=True, text=True,
                                # a test run under & or nohup ignores these, and bash cannot trap what it inherits as ignored
                                preexec_fn=lambda: [signal.signal(s, signal.SIG_DFL) for s in (signal.SIGINT, signal.SIGHUP)], **kw)

    def install(self, *args: str) -> str:
        r = subprocess.run(["bash", str(self.script), *(args or ("--next", self.new))], env=self.env, capture_output=True, text=True, timeout=60)
        self.rc, self.out = r.returncode, r.stdout + r.stderr
        assert (r.returncode == 0) == ("=== DONE" in self.out), self.out
        return self.out

    def install_main(self) -> str:
        r = subprocess.run(["bash", str(self.script)], env=self.env, capture_output=True, text=True, timeout=60)
        self.rc, self.out = r.returncode, r.stdout + r.stderr
        return self.out

    def rollback(self) -> str:
        script = next(self.home.glob("MortimerRollback/release-*/ROLLBACK.sh"))
        r = subprocess.run(["bash", str(script)], env=self.env, capture_output=True, text=True, timeout=60)
        self.rc, self.out = r.returncode, r.stdout + r.stderr
        return self.out

    @property
    def backup(self) -> Path:
        return next(self.home.glob("MortimerRollback/release-*"))

    @property
    def head(self) -> str:
        return self.git(self.prod, "rev-parse", "HEAD")

    @property
    def app(self) -> str | None:
        plist = self.prod / APP / "Contents/Info.plist"
        if not plist.exists():
            return None
        found = re.search(r"MortimerSourceRevision</key><string>(.*?)<", plist.read_text())
        return found[1] if found else plist.read_text().strip()

    @property
    def unfinished(self) -> Path:
        return self.home / "MortimerRollback/unfinished-install"

    @property
    def restarted(self) -> bool:
        return (self.tmp / "restarted").exists()

    def read(self, name: str) -> str:
        return (self.prod / name).read_text()

    def kept(self, text: str) -> bool:
        """Is this text still somewhere the user can find it?"""
        found = subprocess.run(["grep", "-rlF", text, str(self.prod), str(self.home / "MortimerRollback")], capture_output=True, text=True)
        return bool(found.stdout)

    @property
    def receipts(self) -> list[str]:
        return [json.loads(f.read_text())["status"] for f in self.home.glob("MortimerRollback/**/deployment-receipt*.json")]

    def assert_untouched(self) -> None:
        assert (self.rc, self.head, self.app, self.restarted) == (1, self.old, self.old, False), self.out
        assert (self.prod / APP / "Contents/Extra").exists()
        assert not self.unfinished.exists()


def set_tag(path: Path) -> None:
    """Give the file the attribute user.tag=mine. macOS Python has no os.setxattr; its xattr command does the same."""
    if hasattr(os, "setxattr"):
        os.setxattr(path, "user.tag", b"mine")
    else:
        subprocess.run(["xattr", "-w", "user.tag", "mine", str(path)], check=True)


def tag(path: Path) -> bytes:
    """The value of user.tag. A file without it is an error, never an empty answer."""
    if hasattr(os, "getxattr"):
        return os.getxattr(path, "user.tag")
    return subprocess.run(["xattr", "-p", "user.tag", str(path)], check=True, capture_output=True).stdout.removesuffix(b"\n")


# The cases mostly wait for other processes, so this file runs them in up to four
# pytest processes at once. Every case still passes or fails under its own name.
# A few selected cases, or FAULTS_WORKER=1, run right here.
WORKERS = min(4, os.cpu_count() or 1)


def run_beside(names: list[str], where: Path) -> dict[str, str | None]:
    """Run these cases and return what went wrong with each, None for a pass. A case without a result is not in it."""
    started, results = [], {}
    try:
        for n in range(WORKERS):
            out = open(where / f"{n}.txt", "w")
            started.append(subprocess.Popen(
                [sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", f"--rootdir={ROOT}",
                 f"--basetemp={where / str(n)}", f"--junitxml={where / f'{n}.xml'}", *(f"{__file__}::{name}" for name in names[n::WORKERS])],
                cwd=ROOT, env={**os.environ, "FAULTS_WORKER": "1"}, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT))
            out.close()
        end = time.monotonic() + 600
        for p in started:
            p.wait(timeout=max(1, end - time.monotonic()))
    except subprocess.TimeoutExpired:
        pass   # what is missing then fails
    finally:
        for p in started:
            if p.poll() is None:
                p.send_signal(signal.SIGINT)   # lets a case stop what it started
        for p in started:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
    for report in where.glob("*.xml"):
        for case in ElementTree.parse(report).iter("testcase"):
            bad = "\n".join(f"{part.tag}: {part.get('message')}\n{part.text}" for part in case if part.tag in ("failure", "error", "skipped"))
            results[case.get("name")] = "\n".join(filter(None, (results.get(case.get("name")), bad))) or None
    return results


@pytest.fixture(scope="module")
def beside(request, tmp_path_factory):
    names = [item.name for item in request.session.items if item.path == Path(__file__)]
    if os.environ.get("FAULTS_WORKER") or WORKERS < 2 or len(names) < 2 * WORKERS:
        return None
    where = tmp_path_factory.mktemp("beside")
    return where, run_beside(names, where)


@pytest.fixture(autouse=True)
def result_from_beside(request, beside):
    if beside is None:
        return
    where, results = beside
    name = request.node.name

    def report(**_):
        if name not in results:
            pytest.fail("this case has no result\n" + "\n".join(f.read_text()[-2000:] for f in sorted(where.glob("*.txt"))), pytrace=False)
        if results[name] is not None:
            pytest.fail(results[name], pytrace=False)
    request.node.obj = report


@pytest.fixture
def mac(tmp_path, beside):
    return Mac(tmp_path) if beside is None else None


EDIT = 'echo mine > "$PROD/{}"'
MOVE = 'GIT -C "$PROD" checkout -q --detach OTHER'.replace("GIT", str(GIT))
AT_CHECKOUT = 'case "$*" in *"checkout -q "*"--detach $NEW"*) {} ;; esac'   # after the last check, before git acts


def at_checkout(mac: Mac, action: str) -> None:
    mac.fault("git", AT_CHECKOUT.replace("$NEW", mac.new).format(action))


# ------------------------------------------------------------------ no fault

@pytest.mark.parametrize("branch", ["next", "main"])
def test_install_then_rollback(mac, branch):
    mac.write(mac.prod, {REPORT: "rewritten by the app\n"})
    assert "=== DONE" in (mac.install() if branch == "next" else mac.install_main())
    assert not mac.unfinished.exists() and f"Speech code since {mac.old[:7]}: changed" in mac.out
    assert (mac.head, mac.app, mac.read("jarvis/core.py")) == (mac.new, mac.new, "new\n")
    receipt = json.loads((mac.backup / "deployment-receipt.json").read_text())
    assert receipt["status"] == "deployed" and receipt["speech_code_since_prior"] == "changed"
    mac.write(mac.prod, {"jarvis/core.py": "edited after the install\n"})
    assert "rolled back to" in mac.rollback() and mac.rc == 0
    assert (mac.head, mac.app, mac.read("jarvis/core.py")) == (mac.old, mac.old, "old\n")
    assert not (mac.prod / "jarvis/added.py").exists()
    assert "edited after the install" in next(mac.backup.glob("replaced-*.patch")).read_text()
    assert mac.git(mac.prod, "status", "--porcelain") == f"M {REPORT}"
    assert not list((mac.prod / APP).parent.glob("restoring-*"))


# -------------------------------------------------------------- commit races

@pytest.mark.parametrize("when", ["swift", "ditto"])   # during the tests, during the backup
@pytest.mark.parametrize("what", ["commit", "edit", "new swift file"])
def test_change_before_the_last_check_stops_the_install(mac, when, what):
    name = f"{SWIFT}/New.swift" if what == "new swift file" else "jarvis/core.py"
    mac.fault(when, MOVE.replace("OTHER", mac.other) if what == "commit" else EDIT.format(name))
    mac.install()
    assert mac.rc == 1 and mac.app == mac.old and not mac.restarted
    assert mac.head == (mac.other if what == "commit" else mac.old)
    assert ("during the tests" if when == "swift" else "while it was being backed up") in mac.out
    if what != "commit":
        assert mac.read(name) == "mine\n"


@pytest.mark.parametrize("name", ["jarvis/core.py", "jarvis/same.py", "jarvis/added.py", f"{SWIFT}/New.swift", "docs/note.md"])
def test_change_after_the_last_check_is_never_lost(mac, name):
    at_checkout(mac, EDIT.format(name))
    mac.install()
    assert mac.read(name) == "mine\n", mac.out
    if name != "docs/note.md":   # docs are left alone and do not stop an install
        mac.assert_untouched()


def test_commit_after_the_last_check_is_put_back(mac):
    at_checkout(mac, MOVE.replace("OTHER", mac.other))
    mac.install()
    assert (mac.rc, mac.head, mac.app, mac.restarted) == (1, mac.other, mac.old, False), mac.out


@pytest.mark.parametrize("what", ["commit", "edit", "new swift file"])
def test_change_during_the_build_undoes_the_install(mac, what):
    name = f"{SWIFT}/New.swift" if what == "new swift file" else "jarvis/core.py"
    mac.fault("build", MOVE.replace("OTHER", mac.other) if what == "commit" else EDIT.format(name))
    assert "during the app build" in mac.install()
    mac.assert_untouched()
    if what == "commit":
        assert next(mac.backup.glob("replaced-*.commit")).read_text().strip() == mac.other
    if what == "edit":   # git had to discard it, so it must be in the backup folder
        assert "mine" in next(mac.backup.glob("replaced-*.patch")).read_text()
    if what == "new swift file":
        assert mac.read(name) == "mine\n"


def test_change_before_the_restart_undoes_the_install(mac):
    mac.fault("osascript", EDIT.format("jarvis/core.py"))
    mac.install()
    mac.assert_untouched()
    assert "mine" in next(mac.backup.glob("replaced-*.patch")).read_text()


def test_change_during_the_restart_is_not_reported_as_done(mac):
    mac.fault("open", EDIT.format("jarvis/core.py"))
    mac.install()
    assert mac.rc == 1 and "may run code that is not" in mac.out


# ------------------------------------------------------------- backup faults

@pytest.mark.parametrize("command,body", [
    ("git", 'case "$*" in *"status --porcelain"*) [ -d "$HOME"/MortimerRollback/release-* ] && exit 1;; esac'),
    ("git", 'case "$*" in *" diff") exit 1;; esac'),
    ("ditto", 'cp -a "$1" "$2"; exit 1'),
    ("ditto", 'cp -a "$1" "$2"; rm "$2/Contents/Extra"; exit 0'),
    ("ditto", 'mkdir "$(dirname "$2")/ROLLBACK.sh"'),
    ("tar", 'case "$*" in *-czf*) exit 1;; esac'),
    ("tar", 'case "$*" in *-czf*) exec /usr/bin/tar --exclude ./jarvis/core.py "$@";; esac'),
    ("tar", 'case "$*" in *-czf*) exec /usr/bin/tar --exclude ./.env "$@";; esac'),
    ("tar", 'case "$*" in *-czf*) /usr/bin/tar "$@"; f=$(ls "$HOME"/MortimerRollback/release-*/code.tgz); head -c 200 "$f" > "$f.x"; mv "$f.x" "$f"; exit 0;; esac'),
    ("shasum", "exit 1"),
], ids=["status record", "edit record", "app copy fails", "app copy partial", "rollback script", "archive fails",
        "archive misses code", "archive misses settings", "archive cut short", "checksums"])
def test_bad_backup_stops_before_any_change(mac, command, body):
    mac.fault(command, body)
    mac.install()
    mac.assert_untouched()


# Linux and Mac tar differ: the Mac's keeps attributes, and leaves out an own
# "._name" file. A test that needs either behaviour makes it happen itself.
KEEP = 'exec /usr/bin/tar --xattrs "$@"'   # attributes are stored and restored
UNPACKED = 'case "$*" in *-xpzf*) /usr/bin/tar --xattrs "$@" || exit; {}; exit;; esac\n' + KEEP   # "$2" is the folder
LOSE = 'f="$2/{}"; cat "$f" > "$f.new" && chmod 644 "$f.new" && /bin/mv -f "$f.new" "$f"'   # only the attributes go


@pytest.mark.parametrize("name", ["docs/._note.md", "jarvis/same.py", "jarvis/core.py", "notes.local"])
def test_backup_that_would_lose_an_own_file_or_attribute_stops_the_install(mac, name):
    """tar can take an own "._note.md" for the attributes of "note.md" and leave it out without an error."""
    mac.write(mac.prod, {"docs/note.md": "mine\n"})
    if name == "docs/._note.md":
        (mac.prod / name).write_bytes(bytes.fromhex("0005160700020000") + bytes(155))
        mac.fault("tar", f'case "$*" in *-xpzf*) set -- --exclude "._*" "$@";; esac\n{KEEP}')
    else:
        if name == "notes.local":
            mac.write(mac.prod, {name: "mine\n"})
        set_tag(mac.prod / name)
        # tar keeps core.py's, but git writes that file again
        mac.fault("tar", KEEP if name == "jarvis/core.py" else UNPACKED.format(LOSE.format(name)))
    done = mac.install()
    assert "would not restore production as it is now" in done and name in done
    mac.assert_untouched()


def test_attributes_that_come_back_do_not_stop_the_install(mac):
    mac.write(mac.prod, {"docs/note.md": "mine\n", "notes.local": "mine\n"})
    names = ("docs/note.md", "notes.local", "jarvis/same.py")
    for name in names:
        set_tag(mac.prod / name)
    mac.fault("tar", KEEP)
    done = mac.install()
    assert mac.rc == 0 and "compared what a rollback restores" in done, done
    (mac.prod / "docs/note.md").unlink()
    (mac.prod / "notes.local").unlink()
    assert "creation times" in mac.rollback() and mac.rc == 0
    assert [tag(mac.prod / name) for name in names] == [b"mine"] * 3


@pytest.mark.parametrize("kept", [True, False], ids=["kept by tar", "left out by tar"])
def test_own_text_file_with_an_attribute_like_name_comes_back_or_stops_the_install(mac, kept):
    """The Mac's tar left out a plain "._text" with no "text" beside it, so there it stops the install."""
    mac.write(mac.prod, {"docs/._text": "mine\n"})
    mac.fault("tar", UNPACKED.format('echo mine > "$2/docs/._text"' if kept else 'rm -f "$2/docs/._text"'))
    done = mac.install()
    if not kept:
        assert "docs/._text (would be missing)" in done and mac.read("docs/._text") == "mine\n"
        mac.assert_untouched()
        return
    assert mac.rc == 0, done
    (mac.prod / "docs/._text").unlink()
    mac.rollback()
    assert mac.rc == 0 and mac.read("docs/._text") == "mine\n"


@pytest.mark.parametrize("mask", [0o022, 0o077])
def test_rollback_restores_permissions_whatever_the_umask(mac, mask):
    names = {"notes.local": 0o664, "run.local": 0o777, "docs/own.md": 0o600, "jarvis/same.py": 0o644, "jarvis/core.py": 0o644}
    mac.write(mac.prod, {n: "mine\n" for n in names if not n.startswith("jarvis")})
    for name, mode in names.items():
        (mac.prod / name).chmod(mode)
    # as for an ordinary user: without -p, tar applies the umask (root's tar never does)
    mac.fault("tar", 'case "$*" in *-xzf*) set -- --no-same-permissions "$@";; esac')
    mac.install()
    assert mac.rc == 0, mac.out
    for name in names:
        if not name.startswith("jarvis"):
            (mac.prod / name).unlink()
    old = os.umask(mask)
    try:
        mac.rollback()
    finally:
        os.umask(old)
    assert mac.rc == 0 and {n: (mac.prod / n).stat().st_mode & 0o7777 for n in names} == names


def test_permissions_git_would_not_put_back_stop_the_install(mac):
    (mac.prod / "jarvis/core.py").chmod(0o600)
    assert "jarvis/core.py (permissions 600, would be 644)" in mac.install()
    mac.assert_untouched()


LATE_CHANGE = {
    "edit": ("jarvis/core.py", 'echo mine > "$PROD/jarvis/core.py"'),
    "attribute": ("jarvis/core.py", 'python3 -c "import os;os.setxattr(\'$PROD/jarvis/core.py\',\'user.tag\',b\'mine\')"'
                  if hasattr(os, "setxattr") else 'xattr -w user.tag mine "$PROD/jarvis/core.py"'),
    "permissions": ("jarvis/core.py", 'chmod 600 "$PROD/jarvis/core.py"'),
    "own note": ("docs/note.md", 'echo mine > "$PROD/docs/note.md"'),
    "new swift file": (f"{SWIFT}/New.swift", EDIT.format(f"{SWIFT}/New.swift")),
    "commit": ("jarvis/other.py", MOVE),
}


@pytest.mark.parametrize("when", ["during", "after"])
@pytest.mark.parametrize("what", LATE_CHANGE)
def test_change_during_or_after_the_comparison_stops_the_install(mac, what, when):
    """During: production has been read, the copy not yet judged. After: just before the last checks."""
    mac.write(mac.prod, {"docs/note.md": "first\n"})
    name, action = LATE_CHANGE[what]
    hook = '*"diff --no-renames --name-only"*' if when == "during" else '*"$PROD fetch -q origin"*'
    mac.fault("git", f'case "$*" in {hook}) touch "$FAULTS/../changed"; {action.replace("OTHER", mac.other)};; esac')
    mac.install()
    assert (mac.tmp / "changed").exists() and "compared what a rollback restores" in mac.out
    assert (mac.rc, mac.app, mac.restarted) == (1, mac.old, False) and not mac.unfinished.exists(), mac.out
    assert mac.head == (mac.other if what == "commit" else mac.old)
    path = mac.prod / name
    if what == "attribute":
        assert tag(path) == b"mine"
    elif what == "permissions":
        assert path.stat().st_mode & 0o777 == 0o600
    else:
        assert path.read_text() == ("other\n" if what == "commit" else "mine\n")


def test_archive_without_a_checksum_stops_before_any_change(mac):
    mac.fault("shasum", 'case "$*" in *code.tgz*) exit 1;; esac')
    mac.install()
    mac.assert_untouched()


def test_archive_with_an_empty_checksum_stops_before_any_change(mac):
    """An empty checksum equals another empty one, so it must be refused when it is made."""
    mac.fault("shasum", 'case "$*" in *code.tgz*) exit 0;; esac')
    mac.install()
    mac.assert_untouched()


def test_app_replaced_during_the_tests_stops_before_the_backup(mac):
    mac.fault("swift", f'echo {mac.other} > "$PROD/{APP}/Contents/Info.plist"')
    mac.install()
    assert (mac.rc, mac.head, mac.app, mac.restarted) == (1, mac.old, mac.other, False), mac.out
    assert not list(mac.home.glob("MortimerRollback/release-*"))


@pytest.mark.parametrize("when", ["*-czf*", "*/check*"], ids=["before the copy", "after the copy"])
def test_app_replaced_during_the_backup_stops_the_install(mac, when):
    mac.fault("tar", f'case "$*" in {when}) echo {mac.other} > "$PROD/{APP}/Contents/Info.plist";; esac')
    mac.install()
    assert (mac.rc, mac.head, mac.app, mac.restarted) == (1, mac.old, mac.other, False), mac.out
    assert "nothing installed" in mac.out


def test_unreadable_database_stops_before_any_change(mac):
    (mac.prod / "data/jarvis.db").write_text("not a database, and long enough to be read as one")
    mac.install()
    mac.assert_untouched()


# ------------------------------------------------------------ restore faults

NO_SWAP = ('python3-sys', 'case "$*" in *renamex_np*restoring-*) exit 1;; esac')   # the one-step swap is unavailable


def restore_fault(mac: Mac, kind: str) -> None:
    app = "MortimerHost.app"
    if kind.startswith("move"):
        mac.fault(*NO_SWAP)
    mac.fault(*{
        "git": ("git", f'case "$*" in *"checkout -q"*"--detach {mac.old}"*) exit 1;; esac'),
        "unpack": ("tar", 'case "$*" in *"$PROD -xzf"*|*"/unpack-"*) exit 1;; esac'),
        "app copy fails": ("ditto", 'case "$1" in */MortimerRollback/*) exit 1;; esac'),
        "app copy partial": ("ditto", 'case "$1" in */MortimerRollback/*) cp -a "$1" "$2"; rm "$2/Contents/Extra"; exit 0;; esac'),
        "move aside": ("mv", f'case "$1" in "$PROD"/*/{app}) exit 1;; esac'),
        "move in": ("mv", 'case "$1" in */restoring-*) exit 1;; esac'),
    }[kind])


KINDS = ["git", "unpack", "app copy fails", "app copy partial", "move aside", "move in"]
DAMAGE = {"archive damaged": 'echo x >> "$HOME"/MortimerRollback/release-*/code.tgz',
          "app backup missing": 'rm -rf "$HOME"/MortimerRollback/release-*/MortimerHost.app',
          "app backup damaged": 'echo x > "$HOME"/MortimerRollback/release-*/MortimerHost.app/Contents/Extra'}


def test_failed_build_is_undone(mac):
    mac.fault("build-fails", "")
    assert "production code and app restored" in mac.install()
    mac.assert_untouched()
    assert mac.read("jarvis/core.py") == "old\n" and not (mac.prod / "jarvis/added.py").exists()


@pytest.mark.parametrize("kind", [*KINDS, *DAMAGE])
def test_failed_automatic_restore_is_never_called_restored(mac, kind):
    if kind not in DAMAGE:
        restore_fault(mac, kind)
    # an edit after the new app is in place and before the restart
    mac.fault("osascript", EDIT.format("jarvis/core.py") + "\n" + DAMAGE.get(kind, ""))
    mac.install()
    assert mac.rc == 1 and "INCOMPLETE" in mac.out and "app restored" not in mac.out, mac.out
    assert mac.app is not None and not mac.restarted   # some app is always left in place


@pytest.mark.parametrize("kind", [*KINDS, *DAMAGE])
def test_failed_rollback_keeps_an_app_and_says_so(mac, kind):
    mac.install()
    mac.clear()
    if kind in DAMAGE:
        subprocess.run(["bash", "-c", DAMAGE[kind]], env=mac.env, check=True)
    else:
        restore_fault(mac, kind)
    mac.rollback()
    assert mac.rc == 1 and "rolled back to" not in mac.out, mac.out
    assert mac.app is not None and not mac.restarted
    if kind not in DAMAGE:   # with the fault gone, running it again works
        mac.clear()
        assert "rolled back to" in mac.rollback()
        assert (mac.rc, mac.head, mac.app) == (0, mac.old, mac.old)


@pytest.mark.parametrize("command", ["launchctl", "open"])
def test_rollback_reports_what_did_not_restart(mac, command):
    mac.install()
    mac.fault(command, "exit 1")
    mac.rollback()
    assert mac.rc == 1 and "did not restart" in mac.out and "rolled back to" not in mac.out


def test_rollback_recovers_an_installer_killed_during_the_build(mac):
    mac.fault("build", f'rm -rf $A; touch "{mac.tmp}/building"; /bin/sleep 30')
    p = subprocess.Popen(["bash", str(mac.script)], env=mac.env, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        for _ in range(300):
            if (mac.tmp / "building").exists():
                break
            time.sleep(0.1)
        assert (mac.tmp / "building").exists()
    finally:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
    assert (mac.head, mac.app) == (mac.new, mac.old)   # nothing restored the code by itself; the app was never touched
    assert mac.unfinished.read_text().strip() == str(mac.backup / "ROLLBACK.sh")
    mac.clear()
    # The killed installer's lease stops the next one, and so does the marker.
    held = mac.home / "MortimerRollback/.held-deploy.lock"
    assert "An install did not finish" in mac.install() and mac.rc == 1
    held.rename(mac.tmp / "lease")
    assert "an earlier install did not finish" in mac.install() and mac.rc == 1
    (mac.tmp / "lease").rename(held)
    assert "rolled back to" in mac.rollback()
    assert (mac.rc, mac.head, mac.app) == (0, mac.old, mac.old)


# ---------------------------------------------------- app swap, never absent

WATCH = 'for a in "$PROD/macos/MortimerHost/.build/MortimerHost.app"; do [ -e "$a" ] || echo gone >> "$FAULTS/../gap"; done'


@pytest.mark.parametrize("swap", [True, False], ids=["one step", "two moves"])
def test_rollback_works_with_and_without_the_one_step_swap(mac, swap):
    mac.install()
    if not swap:
        mac.fault(*NO_SWAP)
    mac.fault("mv", WATCH)
    mac.fault("ditto", WATCH)
    assert "rolled back to" in mac.rollback()
    assert (mac.rc, mac.head, mac.app) == (0, mac.old, mac.old)
    replaced = next(mac.backup.glob("replaced-*.app"))
    assert (replaced / "Contents/Info.plist").read_text().strip() == mac.new
    assert (mac.tmp / "gap").exists() == (not swap)   # known limit: the fallback has a short gap


def test_replaced_app_that_cannot_be_filed_is_kept(mac):
    mac.install()
    mac.fault("mv", 'case "$1" in */restoring-*) exit 1;; esac')
    assert "the replaced app stays in" in mac.rollback()
    assert (mac.rc, mac.app) == (0, mac.old)
    kept = next((mac.prod / APP).parent.glob("restoring-*"))
    assert (kept / "Contents/Info.plist").read_text().strip() == mac.new


# ------------------------------------------- work or a mismatch at the start

@pytest.mark.parametrize("name", ["jarvis/core.py", f"{SWIFT}/New.swift", "config/x.yaml", "services/x.py"])
def test_work_in_production_stops_the_install(mac, name):
    mac.write(mac.prod, {name: "mine\n"})
    mac.install()
    mac.assert_untouched()
    assert mac.read(name) == "mine\n" and "move that work out" in mac.out   # before the long tests
    assert not list(mac.home.glob("MortimerRollback/release-*"))


def test_unreadable_status_at_the_start_stops_the_install(mac):
    mac.fault("git", 'case "$*" in *"$PROD status --porcelain"*) exit 1;; esac')
    assert "status cannot be read" in mac.install()
    mac.assert_untouched()


def test_app_from_another_commit_stops_the_install(mac):
    mac.write(mac.prod, {f"{APP}/Contents/Info.plist": mac.other + "\n"})
    mac.install()
    assert (mac.rc, mac.head, mac.app) == (1, mac.old, mac.other) and "not from the installed code" in mac.out


# -------------------------------------------------- edits that undo themselves

def test_file_that_comes_and_goes_during_the_build_undoes_the_install(mac):
    name = f"$PROD/{SWIFT}/Ghost.swift"
    mac.fault("build", f'echo mine > "{name}"; ls "$PROD/{SWIFT}" > .build/debug/MortimerHost; rm "{name}"')
    mac.install()
    mac.assert_untouched()
    assert SWIFT in mac.out


def test_edit_undone_during_the_build_undoes_the_install(mac):
    mac.fault("build", 'echo mine > "$PROD/jarvis/core.py"; echo new > "$PROD/jarvis/core.py"')
    mac.install()
    mac.assert_untouched()


def test_edit_undone_during_the_restart_is_not_reported_as_done(mac):
    mac.fault("launchctl", '[ "$1" = kickstart ] && { echo mine > "$PROD/jarvis/core.py"; echo new > "$PROD/jarvis/core.py"; }')
    mac.install()
    assert mac.rc == 1 and "may run code that is not" in mac.out and "ROLLBACK.sh" in mac.out


# --------------------------------------------------------------- interruption

def interrupt(mac: Mac, hook: str, body: str, sig: signal.Signals, wait: int = 30) -> None:
    mac.fault(hook, body + f' touch "{mac.tmp}/waiting"; /bin/sleep {wait};' + (" }" if "{" in body else ""))
    p = mac.start(stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(300):
            if (mac.tmp / "waiting").exists():
                break
            time.sleep(0.1)
        assert (mac.tmp / "waiting").exists()
        mac.clear()
        os.killpg(p.pid, sig)   # as Ctrl-C and a closed window do: the whole group
        mac.out = p.communicate(timeout=40)[0]
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
    mac.rc = p.returncode


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
@pytest.mark.parametrize("when", ["tests", "build"])
def test_interrupted_install_leaves_the_old_build(mac, when, sig):
    interrupt(mac, "swift" if when == "tests" else "build", "" if when == "tests" else "rm -rf $A;", sig)
    mac.assert_untouched()
    assert "interrupted" in mac.out
    assert mac.read("jarvis/core.py") == "old\n"
    assert not (mac.home / "MortimerRollback/.held-deploy.lock").exists()


def test_interruption_during_the_restart_names_the_way_back(mac):
    interrupt(mac, "launchctl", '[ "$1" = kickstart ] && {', signal.SIGINT)
    assert mac.rc == 1 and mac.head == mac.new and "The new code is installed" in mac.out
    assert mac.unfinished.exists() and "rolled back to" in mac.rollback()
    assert (mac.rc, mac.head, mac.app) == (0, mac.old, mac.old) and not mac.unfinished.exists()


def test_closed_output_does_not_stop_an_install_halfway(mac):
    mac.fault("build", f'touch "{mac.tmp}/waiting"; /bin/sleep 1')
    p = mac.start(stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for line in p.stdout:
        if "building app" in line:
            break
    p.stdout.close()
    p.wait(timeout=60)
    log = next(mac.home.glob("MortimerRollback/logs/deploy-main-*.log"))
    for _ in range(50):
        if "=== DONE" in log.read_text() or "STOPPED" in log.read_text():
            break
        time.sleep(0.1)
    mac.rc, mac.out = p.returncode, log.read_text()
    assert (mac.head, mac.app) in ((mac.new, mac.new), (mac.old, mac.old)), mac.out   # whole, one way or the other
    assert ("=== DONE" in mac.out) == (mac.app == mac.new) and not mac.unfinished.exists()


def test_output_closed_while_an_install_is_undone_does_not_spoil_the_restore(mac):
    """bash 3.2 keeps what it could not write and adds it to what it reads next, such as a checksum."""
    mac.write(mac.prod, {"docs/note.md": "earlier\n"})
    mac.fault("build-fails", "")
    mac.fault("build", f'echo later > "$PROD/docs/note.md"; touch "{mac.tmp}/waiting"; /bin/sleep 1')   # makes the restore say something
    p = mac.start(stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for line in p.stdout:
        if "building app" in line:
            break
    p.stdout.close()
    mac.rc, mac.out = p.wait(timeout=60), "closed"
    assert (mac.tmp / "waiting").exists() and mac.read("docs/note.md") == "later\n"
    mac.assert_untouched()


HANGUP = '$([ ! -e "$FAULTS/hangup" ] || . "$FAULTS/hangup")'


def test_hangup_as_the_output_closes_does_not_spoil_the_restore(mac):
    """A closed window does both. The hang-up is handled first, before the failed write is."""
    plain = 'builtin echo "$@"; '
    text = mac.script.read_text()
    assert text.count(plain) == 1
    mac.script.write_text(text.replace(plain, f'builtin echo "$@"{HANGUP}; '))   # arrives just before the text is written
    mac.fault("build", f'touch "{mac.tmp}/waiting"; /bin/sleep 1')
    mac.fault("hangup", f"""if [ -n "${{BUILT:-}}" ] && [ ! -e "{mac.tmp}/hung" ]; then   # the first message after the build
      for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do   # until the log writer is gone
        /bin/echo . >&2 2>/dev/null || {{ touch "{mac.tmp}/hung"; kill -HUP $$; break; }}
        /bin/sleep 0.1
      done
    fi""")
    p = mac.start(stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for line in p.stdout:
        if "building app" in line:
            break
    p.stdout.close()
    mac.rc, mac.out = p.wait(timeout=60), next(mac.home.glob("MortimerRollback/logs/deploy-main-*.log")).read_text()
    assert (mac.tmp / "hung").exists() and "the output was closed" not in mac.out   # so it was the hang-up that was handled
    mac.assert_untouched()


@pytest.mark.parametrize("restarts", [True, False])
def test_rollback_with_its_output_closed_tells_the_truth(mac, restarts):
    mac.write(mac.prod, {"docs/note.md": "earlier\n"})
    mac.install()
    assert mac.rc == 0, mac.out
    mac.write(mac.prod, {"docs/note.md": "later\n"})   # makes the rollback say something before it checks the app
    mac.clear()
    if not restarts:   # accepted, but no process comes up
        mac.fault("launchctl", '[ "$1" != print ] || exit 1')
    read, write = os.pipe()
    os.close(read)
    try:
        mac.rc = subprocess.run(["bash", str(mac.backup / "ROLLBACK.sh")], env=mac.env, stdout=write, stderr=write, timeout=60).returncode
    finally:
        os.close(write)
    assert (mac.head, mac.app, mac.restarted) == (mac.old, mac.old, True)
    assert mac.unfinished.exists() == (not restarts)   # cleared only by a finished rollback
    assert mac.rc == 1   # when it did finish, because its last line could not be written


# ------------------------------------------------------------ speech reporting

COMPARE = 'case "$*" in *"diff --quiet"*"-- services/mortimer-speech"*) exit {};; esac'


@pytest.mark.parametrize("code,said", [(0, "unchanged"), (1, "changed"), (128, "unknown"), (129, "unknown")])
def test_speech_service_is_reported_as_git_answered(mac, code, said):
    mac.fault("git", COMPARE.format(code))
    assert "=== DONE" in mac.install()
    assert ("NOTE: services/mortimer-speech changed." in mac.out) == (code == 1)
    assert ("could not tell whether services/mortimer-speech changed" in mac.out) == (code > 1)
    assert f"Speech code since {mac.old[:7]}: {said}" in mac.out
    assert json.loads((mac.backup / "deployment-receipt.json").read_text())["speech_code_since_prior"] == said


# ------------------------------------------------- services that did not restart

SERVICES = ["vault", "bot", "extractor", "admin", "costs"]


@pytest.mark.parametrize("which", ["all", *SERVICES])
@pytest.mark.parametrize("how", ["refused", "same process", "refused, new process"])
def test_service_that_did_not_restart_is_never_called_deployed(mac, which, how):
    """The old process still answers its health check, so health proves nothing."""
    label = "*" if which == "all" else f"*.{which}"
    new = 'echo $((RANDOM + 100)) > "$FAULTS/../pid-${3##*/}";' if "new process" in how else ""   # it died and came back by itself
    mac.fault("launchctl", f'case "$1 $3" in "kickstart "{label}) {new} exit {int("refused" in how)};; esac')
    mac.install()
    assert mac.rc == 1 and "deployed" not in mac.receipts and "ROLLBACK.sh" in mac.out, mac.out
    assert all(s in mac.out.split("STOPPED:")[1] for s in (SERVICES if which == "all" else [which]))
    assert mac.unfinished.exists()
    mac.clear()
    assert "rolled back to" in mac.rollback()
    assert (mac.rc, mac.head, mac.app) == (0, mac.old, mac.old)


# ------------------------------------------- a backup changed after it was made

BACKUP = 'cd "$HOME"/MortimerRollback/release-*/ && '
CUT = "{ [ ! -e backup.sha256 ] || { head -1 backup.sha256 > x && mv x backup.sha256; }; } && "
TAMPER = {
    "list cut, app file gone": CUT + "rm MortimerHost.app/Contents/Extra",
    "list and app rewritten": "echo y > MortimerHost.app/Contents/Extra; (shasum -a 256 code.tgz; find MortimerHost.app -type f -exec shasum -a 256 {} +) > backup.sha256",
    "archive rewritten": "mkdir y && tar -C y -xzf code.tgz && echo changed > y/.env && tar -C y -czf code.tgz . && rm -r y",
    "app file gone": "rm MortimerHost.app/Contents/Extra",
    "app file added": "echo x > MortimerHost.app/Contents/More",
    "link gone": "rm MortimerHost.app/Contents/Current",
    "link moved": "ln -sfn /tmp MortimerHost.app/Contents/Current",
    "not executable": "chmod a-x MortimerHost.app/Contents/MacOS/MortimerHost",
}


@pytest.mark.parametrize("kind", TAMPER)
def test_rollback_refuses_a_backup_changed_after_it_was_made(mac, kind):
    mac.install()
    subprocess.run(["bash", "-c", BACKUP + TAMPER[kind]], env=mac.env, check=True)
    mac.clear()
    mac.rollback()
    assert mac.rc == 1 and "rolled back to" not in mac.out and "nothing was touched" in mac.out, mac.out
    assert "is not the one that was made" in mac.out   # refused for what it is, before it is unpacked
    assert (mac.head, mac.app, mac.restarted) == (mac.new, mac.new, False)


# --------------------------------------------------- work that a restore replaces

@pytest.mark.parametrize("name", ["docs/note.md", "notes.local", "config/mine.yaml", "jarvis/gone.py", "jarvis/core.py", ".env"])
@pytest.mark.parametrize("before", [True, False], ids=["there before", "new"])
def test_rollback_keeps_what_was_written_after_the_install(mac, name, before):
    if before and name in ("docs/note.md", "notes.local"):
        mac.write(mac.prod, {name: "earlier\n"})
    mac.install()
    assert mac.rc == 0, mac.out
    mac.write(mac.prod, {name: "written after the install\n"})
    assert "rolled back to" in mac.rollback()
    assert mac.kept("written after the install"), mac.out
    if name in ("docs/note.md", "notes.local", "config/mine.yaml"):
        assert mac.read(name) == "written after the install\n"   # the install never touched it


def test_rollback_brings_back_a_deleted_untracked_file_and_the_settings(mac):
    mac.write(mac.prod, {"docs/note.md": "earlier\n"})
    mac.install()
    (mac.prod / "docs/note.md").unlink()
    mac.write(mac.prod, {".env": "SETTING=new\n"})
    assert "rolled back to" in mac.rollback()
    assert (mac.read("docs/note.md"), mac.read(".env")) == ("earlier\n", "SETTING=old\n")
    assert mac.kept("SETTING=new")


@pytest.mark.parametrize("command,body", [
    ("git", 'case "$*" in *"diff --binary"*) exit 1;; esac'),
    ("git", 'case "$*" in *"diff --binary"*) echo partial; exit 1;; esac'),
    ("git", 'case "$*" in *"diff --name-only"*|*"diff --binary"*) exit 128;; esac'),
], ids=["fails", "fails partway", "no list either"])
def test_rollback_that_cannot_save_edits_touches_nothing(mac, command, body):
    mac.install()
    mac.write(mac.prod, {"jarvis/core.py": "precious edit\n"})
    mac.clear()
    mac.fault(command, body)
    mac.rollback()
    assert mac.rc == 1 and mac.read("jarvis/core.py") == "precious edit\n", mac.out
    assert (mac.head, mac.app, mac.restarted) == (mac.new, mac.new, False) and "nothing was touched" in mac.out
    mac.clear()   # and once it can, it goes back and keeps the edit
    assert "rolled back to" in mac.rollback() and mac.kept("precious edit")


def test_rollback_keeps_an_edit_that_was_only_staged(mac):
    mac.install()
    mac.write(mac.prod, {"jarvis/core.py": "only staged\n"})
    mac.git(mac.prod, "add", "jarvis/core.py")
    mac.write(mac.prod, {"jarvis/core.py": "new\n"})
    assert "rolled back to" in mac.rollback()
    patches = "".join(f.read_text() for f in mac.backup.glob("replaced-*.patch*"))
    assert "only staged" in patches


LATE = {   # when the edit lands, by the command that has just run or is about to
    "after the edits were saved": ("git", 'case "$*" in *"diff --binary HEAD"*) "$REAL" "$@"; r=$?; {}; exit $r;; esac'),
    "just before the checkout": ("git", 'case "$*" in *"checkout -q"*"--detach $OLD"*) {};; esac'),
    "while the archive unpacks": ("tar", 'case "$*" in *-xpzf*) {};; esac'),
}


@pytest.mark.parametrize("when", LATE)
@pytest.mark.parametrize("name", ["jarvis/core.py", "jarvis/same.py", "docs/note.md"])
def test_edit_during_a_rollback_is_never_lost(mac, when, name):
    mac.write(mac.prod, {"docs/note.md": "earlier\n"})
    mac.install()
    assert mac.rc == 0, mac.out
    command, body = LATE[when]
    once = f'[ -e "{mac.tmp}/once" ] || {{ touch "{mac.tmp}/once"; echo "late edit" > "$PROD/{name}"; }}'
    mac.fault(command, body.format(once).replace("$REAL", GIT).replace("$OLD", mac.old))
    mac.rollback()
    assert (mac.tmp / "once").exists() and mac.kept("late edit"), mac.out
    if name != "docs/note.md" and mac.rc == 0:
        assert mac.git(mac.prod, "status", "--porcelain", "-uno") == ""   # success only on clean code


# -------------------------------------------------------- receipts and markers

@pytest.mark.parametrize("command,body", [
    ("open", EDIT.format("jarvis/core.py")),
    ("ps", EDIT.format("jarvis/core.py")),
    ("lsof", "echo n/somewhere/else; exit 0"),
    ("PlistBuddy", '[ -e "$FAULTS/../app-open" ] && exit 1'),
], ids=["edit before the last check", "edit while the receipt is made", "service elsewhere", "receipt fails"])
def test_receipt_and_exit_status_agree(mac, command, body):
    mac.fault(command, body)
    mac.install()
    assert ("deployed" in mac.receipts) == (mac.rc == 0), (mac.receipts, mac.out)
    if command != "ps":   # that edit comes after the last check
        assert mac.rc == 1


@pytest.mark.parametrize("when", ["before it is written", "after it is written"])
def test_interruption_while_the_receipt_is_made_agrees_with_it(mac, when):
    if when.startswith("after"):
        (mac.prod / ".venv/bin/python").write_text(
            f'#!/bin/bash\n{sys.executable} "$@"; r=$?\n'
            'ls "$HOME"/MortimerRollback/release-*/deployment-receipt.json >/dev/null 2>&1 && [ -e "$FAULTS/receipt" ] && . "$FAULTS/receipt"\nexit $r\n')
    interrupt(mac, "receipt" if when.startswith("after") else "lsof", "", signal.SIGINT, wait=3)
    assert (mac.rc == 0) == ("=== DONE" in mac.out)
    assert ("deployed" in mac.receipts) == (mac.rc == 0), (mac.receipts, mac.out)


@pytest.mark.parametrize("own", [True, False])
def test_rollback_clears_only_its_own_marker(mac, own):
    mac.install()
    text = str(mac.backup / "ROLLBACK.sh") if own else str(mac.home / "MortimerRollback/release-newer/ROLLBACK.sh")
    mac.unfinished.write_text(text + "\n")
    mac.clear()
    mac.rollback()
    if own:
        assert mac.rc == 0 and "rolled back to" in mac.out and not mac.unfinished.exists()
    else:   # going back past an unfinished install would strand it
        assert mac.rc == 1 and mac.unfinished.read_text() == text + "\n" and text in mac.out
        assert (mac.head, mac.app, mac.restarted) == (mac.new, mac.new, False)


def lease(mac: Mac, pid: str, started: str = "") -> Path:
    path = mac.home / "MortimerRollback/.held-deploy.lock"
    path.mkdir()
    (path / "owner.json").write_text(json.dumps({"token": "t", "pid": 1, "main_pid": pid, "started": started}, indent=2))
    return path


@pytest.mark.parametrize("owner", ["running", "dead, no marker", "dead, other marker", "unknown", "dead, own marker"])
def test_rollback_waits_for_its_turn(mac, owner):
    mac.install()
    mac.clear()
    dead = subprocess.Popen(["true"])
    dead.wait()
    started = subprocess.run(["ps", "-o", "lstart=", "-p", str(os.getpid())], env=mac.env, capture_output=True, text=True).stdout.strip()
    pid, when = {"running": (str(os.getpid()), started), "unknown": ("", "")}.get(owner, (str(dead.pid), "then"))
    path = lease(mac, pid, when)
    own = str(mac.backup / "ROLLBACK.sh")
    marker = {"running": own, "dead, own marker": own, "dead, other marker": "/elsewhere/ROLLBACK.sh"}.get(owner)
    if marker:
        mac.unfinished.write_text(marker + "\n")
    before = (path / "owner.json").read_text()
    mac.rollback()
    if owner == "dead, own marker":
        assert mac.rc == 0 and not path.exists() and not mac.unfinished.exists(), mac.out
    else:
        assert mac.rc == 1 and "NOT STARTED" in mac.out and (path / "owner.json").read_text() == before, mac.out
        assert (mac.head, mac.app, mac.restarted) == (mac.new, mac.new, False)
        assert not marker or mac.unfinished.read_text() == marker + "\n"


def test_rollback_does_not_run_beside_an_install(mac):
    mac.install()
    first = mac.backup / "ROLLBACK.sh"
    shutil.copytree(mac.backup, mac.tmp / "keep", symlinks=True)
    assert "rolled back to" in mac.rollback()
    mac.fault("build", f'touch "{mac.tmp}/waiting"; /bin/sleep 6')
    p = mac.start(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(300):
            if (mac.tmp / "waiting").exists():
                break
            time.sleep(0.1)
        r = subprocess.run(["bash", str(first)], env=mac.env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 1 and "is running" in r.stdout, r.stdout
        assert p.wait(timeout=60) == 0 and mac.head == mac.new
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)


@pytest.mark.parametrize("swap", [True, False], ids=["one step", "two moves"])
def test_rollback_killed_while_replacing_the_app_can_be_run_again(mac, swap):
    mac.install()
    mac.clear()
    if not swap:
        mac.fault(*NO_SWAP)
    mac.fault("mv", 'case "$2" in */replaced-*.app) /bin/mv "$@"; kill -9 $PPID; exit;; esac')
    mac.rollback()
    assert mac.rc == -9 and (mac.app is None) == (not swap)   # known limit: two moves leave a gap
    assert mac.unfinished.read_text().strip() == str(mac.backup / "ROLLBACK.sh")
    mac.clear()
    assert "rolled back to" in mac.rollback(), mac.out
    assert (mac.rc, mac.head, mac.app, mac.unfinished.exists()) == (0, mac.old, mac.old, False)


def test_no_install_where_the_app_cannot_be_replaced_in_one_step(mac):
    mac.fault("python3-sys", 'case "$*" in *renamex_np*swap-check*) exit 1;; esac')
    mac.install()
    mac.assert_untouched()
    assert "in one step" in mac.out


@pytest.mark.parametrize("when", ["swift", "osascript", "open"])
def test_changed_app_is_never_called_deployed(mac, when):
    mac.fault(when, f'echo {mac.other} > "$PROD/{APP}/Contents/Info.plist"')
    mac.install()
    assert mac.rc == 1 and "deployed" not in mac.receipts and "rolled back" not in mac.out
    if when != "open":
        assert not mac.restarted


# ---------------------------------------- a target whose script deletes the app

OLDER = ROOT / "tests/fixtures/deploy/bundle-4b81408c.sh"   # as in e4588686 and in f2df1002
SCRIPTS = {"older": OLDER, "current": ROOT / "macos/MortimerHost/scripts/bundle.sh"}


def installed_app(mac: Mac) -> tuple:
    """The very same folder with the same content, not an equal copy."""
    app = mac.prod / APP
    return app.stat().st_ino, sorted((str(f.relative_to(app)), f.lstat().st_ino, f.lstat().st_mtime_ns, f.lstat().st_mode) for f in app.rglob("*"))


def test_the_older_script_is_the_real_one():
    assert subprocess.run(["git", "hash-object", "--no-filters", str(OLDER)], capture_output=True, text=True).stdout.startswith("4b81408c")
    assert 'rm -rf "$APP"' in OLDER.read_text()


@pytest.mark.parametrize("watched", [True, False])   # without: the failures below come from their faults alone
@pytest.mark.parametrize("script", SCRIPTS)
def test_real_build_script_installs_without_a_moment_without_the_app(tmp_path, script, watched):
    mac = Mac(tmp_path, SCRIPTS[script].read_text())
    for command in ("codesign", "security", "swift", "python3-sys"):
        if watched:
            mac.fault(command, WATCH)
    mac.install()
    assert (mac.rc, mac.head, mac.app) == (0, mac.new, mac.new), mac.out
    assert not (tmp_path / "gap").exists()
    # compiled in production, because the app keeps that path in it
    assert (mac.prod / APP / "Contents/MacOS/MortimerHost").read_text().splitlines()[0] == str(mac.prod / "macos/MortimerHost")
    assert (mac.prod / APP / "Contents/MacOS/WebRTC.framework/WebRTC").exists()
    assert mac.git(mac.prod, "diff", "HEAD", "--stat") == "" and not list((mac.prod / APP).parent.glob("making-*"))
    assert "rolled back to" in mac.rollback() and (mac.head, mac.app) == (mac.old, mac.old)


BUILD_FAULTS = {
    "compiler": ("swift", 'case "$*" in "build -c "*) exit 1;; esac'),
    "no framework": ("swift", 'case "$*" in "build -c "*) mkdir -p .build/debug; echo x > .build/debug/MortimerHost; exit 0;; esac'),
    "signing": ("codesign", 'case "$1" in --force) exit 1;; esac'),
    "signature check": ("codesign", 'case "$1" in --verify) exit 1;; esac'),
    "replacement": ("python3-sys", 'case "$*" in *renamex_np*making-*) exit 1;; esac'),
}


@pytest.mark.parametrize("kind", BUILD_FAULTS)
@pytest.mark.parametrize("script", SCRIPTS)
def test_failed_real_build_never_touches_the_installed_app(tmp_path, script, kind):
    mac = Mac(tmp_path, SCRIPTS[script].read_text())
    before = installed_app(mac)
    mac.fault(*BUILD_FAULTS[kind])
    mac.install()
    mac.assert_untouched()
    assert "production code and app restored" in mac.out and installed_app(mac) == before
    assert ("could not replace the old one in one step" in mac.out) == (kind == "replacement"), mac.out
    assert not list((mac.prod / APP).parent.glob("making-*"))


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGKILL])
@pytest.mark.parametrize("script", SCRIPTS)
def test_real_build_stopped_halfway_never_touches_the_installed_app(tmp_path, script, sig):
    mac = Mac(tmp_path, SCRIPTS[script].read_text())
    before = installed_app(mac)
    interrupt(mac, "codesign", "", sig)
    assert installed_app(mac) == before and not mac.restarted
    if sig == signal.SIGKILL:
        assert mac.head == mac.new and "rolled back to" in mac.rollback()
        assert installed_app(mac) == before
    assert (mac.head, mac.app) == (mac.old, mac.old)


def test_build_script_that_reaches_the_installed_app_anyway_is_undone(mac):
    mac.fault("build", f'rm -rf "$PROD/{APP}"')
    assert "the installed app changed during the app build" in mac.install()
    mac.assert_untouched()


def test_build_script_changed_at_the_last_moment_is_not_run(mac):
    """It is changed back at once, so only a comparison with the commit can tell."""
    script = "macos/MortimerHost/scripts/bundle.sh"
    mac.fake("cp", f'case "$*" in *making-*) echo "touch {mac.tmp}/ran" >> "$PROD/{script}"; /bin/cp "$@"; git -C "$PROD" checkout -q -- {script}; exit;; esac\nexec /bin/cp "$@"')
    mac.install()
    mac.assert_untouched()
    assert "could not be prepared" in mac.out and not (mac.tmp / "ran").exists()


def test_build_for_another_commit_never_touches_the_installed_app(mac):
    before = installed_app(mac)
    mac.fault("build", f"MORTIMER_SOURCE_REVISION={mac.other}")
    mac.install()
    mac.assert_untouched()
    assert installed_app(mac) == before


# ------------------------------------------------------------------- the log

def test_log_is_complete_when_the_installer_exits(mac):
    """Checked at once: a log that is still being written is not a record."""
    mac.fake("tee", 'all=$(cat); /bin/sleep 1; echo "$all" | /usr/bin/tee "$@"')   # a slow disk
    p = mac.start(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p.wait(timeout=60)
    log = next(mac.home.glob("MortimerRollback/logs/deploy-main-*.log")).read_text()
    assert p.returncode == 0 and "=== DONE" in log and "=== 0. target" in log


def test_installer_that_cannot_log_changes_nothing(mac):
    mac.fake("mkfifo", "exit 1")
    r = subprocess.run(["bash", str(mac.script), "--next", mac.new], env=mac.env, capture_output=True, text=True, timeout=60)
    mac.rc, mac.out = r.returncode, r.stdout + r.stderr
    mac.assert_untouched()
    assert "cannot start the log" in mac.out


def test_installer_needs_no_dev_fd():
    """A sandbox can refuse /dev/fd, and bash then runs on without its log."""
    code = [line for line in SCRIPT.read_text().splitlines() if not line.lstrip().startswith("#")]
    assert not [line for line in code if ">(" in line or "<(" in line]
