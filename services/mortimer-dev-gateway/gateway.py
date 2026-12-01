"""WS-45 local diagnostic core. No network listener or execution API."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import platform
import re
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

MAX_REQUEST = 16384
MAX_AUDIT = 1024 * 1024
TOOLS = ("health", "hardware", "checkout")


def audit(path: Path, operation: str, result: str, request_id: str) -> None:
    """Require an operator-created private directory; fail closed at capacity."""
    parent = path.parent
    dfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(dfd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError("private audit directory required")
        fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK,
                     0o600, dir_fd=dfd)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise PermissionError("private audit file required")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            record = (json.dumps({"time": int(time.time()), "operation": operation,
                                  "result": result, "request_id": request_id}) + "\n").encode()
            if os.fstat(fd).st_size + len(record) > MAX_AUDIT:
                raise OSError("audit capacity reached")
            if os.write(fd, record) != len(record):
                raise OSError("incomplete audit write")
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        os.close(dfd)


def checkout(root: Path) -> dict:
    # Operator-selected dedicated checkout only. No status scan: Git clean
    # filters can execute during status, so dirty state remains deferred.
    if not (root / ".git").exists():
        raise ValueError("checkout required")
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0",
           "GIT_OPTIONAL_LOCKS": "0"}
    p = subprocess.run(["/usr/bin/git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                        "-c", "core.hooksPath=/dev/null", "rev-parse", "--verify", "HEAD"],
                       cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=3, check=True)
    revision = p.stdout.strip().decode("ascii")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
        raise ValueError("invalid revision")
    return {"revision": revision, "dirty": None, "dirty_state": "not_measured"}


def hardware() -> dict:
    system = platform.system()
    if system == "Darwin":
        p = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], check=True,
                           timeout=3, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, env={"LC_ALL": "C"})
        memory = int(p.stdout)
    else:
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    return {"os": system, "version": platform.mac_ver()[0] if system == "Darwin" else platform.release(),
            "architecture": platform.machine(), "memory_bytes": memory}


def reject_duplicates(pairs: list) -> dict:
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def handle(raw: bytes, root: Path, audit_path: Path) -> dict:
    request_id = uuid.uuid4().hex
    operation = "invalid"
    try:
        if len(raw) > MAX_REQUEST:
            raise ValueError("request too large")
        request = json.loads(raw, object_pairs_hook=reject_duplicates)
        if (type(request) is not dict or set(request) != {"operation"}
                or type(request["operation"]) is not str or request["operation"] not in TOOLS):
            raise ValueError("invalid request")
        operation = request["operation"]
    except (ValueError, UnicodeError, RecursionError):
        response = {"ok": False, "error": "invalid_request"}
    else:
        try:
            data = {"health": lambda: {"mode": "read_only", "network": False},
                    "hardware": hardware, "checkout": lambda: checkout(root)}[operation]()
            response = {"ok": True, "data": data}
        except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
            response = {"ok": False, "error": "diagnostic_failed"}
    try:
        audit(audit_path, operation, "ok" if response["ok"] else response["error"], request_id)
    except OSError:
        response = {"ok": False, "error": "audit_unavailable"}
    return {"request_id": request_id, **response}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    args = parser.parse_args()
    root = args.checkout.resolve(strict=True)
    if "jarvis-voice-ai-clean" in root.parts or not root.is_dir():
        parser.error("dedicated non-production checkout required")
    while True:
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if not raw:
            return 0
        print(json.dumps(handle(raw, root, args.audit)), flush=True)
        if len(raw) > MAX_REQUEST or not raw.endswith(b"\n"):
            return 2  # refuse rather than process trailing fragments


if __name__ == "__main__":
    raise SystemExit(main())
