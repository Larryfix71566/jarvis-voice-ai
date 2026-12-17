"""Run the pinned text model once in a disposable, IP-denied macOS process."""
from __future__ import annotations

import argparse
import http.client
import json
import re
import resource
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.private_memory_eval import (
    BASELINE,
    CANDIDATES,
    CASES,
    RUNNER,
    Candidate,
    Refusal,
    percentile,
    request,
    verdict,
    verify_assets,
)

# The guard and model run in the same restricted process. No listening TCP port,
# user preferences, inherited proxy settings, credentials or persistent daemon.
PROFILE = """(version 1)(allow default)(deny network*)
(allow network* (local unix-socket) (remote unix-socket))
(deny file-read* file-write* (subpath "/Users"))"""
GUARD = """
import errno, os, socket, sys
for family, address in [(socket.AF_INET, '127.0.0.1'), (socket.AF_INET6, '::1')]:
    with socket.socket(family) as s:
        if s.connect_ex((address, 9)) not in (errno.EPERM, errno.EACCES):
            sys.exit(71)
    with socket.socket(family) as s:
        try:
            s.bind((address, 0))
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES):
                sys.exit(71)
        else:
            sys.exit(71)
os.execv(sys.argv[1], sys.argv[1:])
"""


class LocalConnection(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def query(path: Path, deadline: float, payload: dict | None = None) -> dict:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Refusal("deadline")
    client = LocalConnection(path, min(remaining, 30))
    try:
        if payload is None:
            client.request("GET", "/health")
        else:
            client.request("POST", "/v1/chat/completions", json.dumps(payload),
                           {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise Refusal("unexpected_status")
        raw = response.read(65537)
        if len(raw) > 65536:
            raise Refusal("oversize")
        return json.loads(raw)
    except TimeoutError as exc:
        raise Refusal("request_timeout") from exc
    finally:
        client.close()


def swap_mib() -> float:
    """macOS pressure level 1 is normal. Refuse unknown or elevated readings."""
    sample = subprocess.check_output(
        ["/usr/sbin/sysctl", "vm.swapusage", "kern.memorystatus_vm_pressure_level"],
        text=True, timeout=4, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    swap = re.search(r"used =\s+([0-9.]+)M", sample)
    if not swap or not re.search(r"^kern.memorystatus_vm_pressure_level:\s+1$", sample, re.MULTILINE):
        raise Refusal("memory_pressure_or_unknown")
    return float(swap[1])


class PressureGuard:
    """Abort only the disposable runner, even during a blocking model request."""

    def __init__(self):
        self.initial = self.previous = self.peak = swap_mib()
        self.rising = 0
        self.stopped = threading.Event()
        self.failure = None

    def sample(self):
        current = swap_mib()
        self.peak = max(self.peak, current)
        self.rising = self.rising + 1 if current > self.previous + 8 else 0
        self.previous = current
        if self.rising >= 3 or current - self.initial > 384:
            raise Refusal("swap_growth")

    def watch(self, proc, deadline):
        try:
            while not self.stopped.wait(.8):
                if time.monotonic() >= deadline:
                    raise Refusal("deadline")
                self.sample()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.failure = exc if isinstance(exc, Refusal) else Refusal("monitor_unavailable")
            proc.kill()


def trial(runner: Path, model: Path, folder: Path, *, legacy_pair: bool = False,
          candidate: Candidate = BASELINE, cpu: bool = False) -> dict:
    path = folder / "trial.sock"
    command = [
        "/usr/bin/sandbox-exec", "-p", PROFILE, "/usr/bin/python3", "-ISB", "-c", GUARD,
        str(runner), "--offline", "--host", str(path), "--model", str(model), "--alias", candidate.tag,
        "--no-mmproj", "--no-ui", "--no-slots", "--no-cache-prompt", "--reasoning", "off",
        "--ctx-size", "4096", "--parallel", "1", "--threads", "4", "--timeout", "30",
    ]
    if cpu:
        # Keep weights file-backed and leave the GPU available. The sealed
        # inputs plus the output budget fit comfortably in 1024 tokens.
        command[command.index("--ctx-size") + 1] = "1024"
        command.extend(["--device", "none", "--gpu-layers", "0", "--no-repack",
                        "--batch-size", "128", "--ubatch-size", "64", "--no-warmup"])
    # This standalone evaluation is serial. Do not share the machine with
    # a known model server or interfere with a build that is already running.
    for name in ("llama-server", "ollama", "mlx_lm.server", "swift-test", "xcodebuild"):
        status = subprocess.run(
            ["/usr/bin/pgrep", "-x", name], timeout=4, capture_output=True,
            env={"PATH": "/usr/bin:/bin"}, check=False,
        )
        if status.returncode != 1:
            raise Refusal("busy_or_unknown")
    guard = PressureGuard()
    start = time.monotonic()
    deadline = start + 120
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "TMPDIR": str(folder)}
    with subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        monitor = threading.Thread(target=guard.watch, args=(proc, deadline), daemon=True)
        monitor.start()
        try:
            while time.monotonic() < start + 45:
                if proc.poll() is not None:
                    raise Refusal("ip_guard" if proc.returncode == 71 else "runner_stopped")
                if path.is_socket():
                    try:
                        if query(path, start + 45).get("status") == "ok":
                            break
                    except (ConnectionRefusedError, Refusal):
                        pass
                time.sleep(0.1)
            else:
                raise Refusal("startup_deadline")
            ready = time.monotonic()
            times, failed = [], {}
            for case in CASES:
                before = time.monotonic()
                payload = request(case, legacy_pair=legacy_pair, candidate=candidate)
                try:
                    reply = query(path, deadline, payload)
                except Refusal as exc:
                    raise Refusal(f"{exc} at {case.name} after {len(times)} cases") from exc
                times.append(1000 * (time.monotonic() - before))
                result = verdict(case, reply, candidate=candidate)
                if result != "pass":
                    failed[case.name] = result
        finally:
            guard.stopped.set()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            monitor.join()
            if guard.failure is not None:
                raise guard.failure
    return {
        "system_swap_peak_growth_mib": round(guard.peak - guard.initial, 1),
        "profile": "cpu_1024" if cpu else "default_4096",
        "evidence": "legacy_pair" if legacy_pair else "user_only",
        "model": candidate.tag, "runner_sha256": RUNNER, "manifest_sha256": candidate.manifest,
        "transport": "unix", "ipv4_ipv6_connect_bind_denied": True,
        "passed": len(CASES) - len(failed), "total": len(CASES), "failed": failed,
        "ready_ms": round(1000 * (ready - start)), "first_ms": round(times[0]),
        "warm_p50_ms": percentile(times[1:], .50), "warm_p95_ms": percentile(times[1:], .95),
        "child_max_rss_bytes": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", required=True, type=Path)
    parser.add_argument("--candidate", choices=tuple(CANDIDATES), default="qwen4",
                        help="Select one pinned local model, with no download or fallback")
    parser.add_argument("--cpu", action="store_true",
                        help="Use the small CPU-only trial profile for all comparisons")
    parser.add_argument("--legacy-pair", action="store_true",
                        help="Compare with the legacy paired evidence boundary")
    args = parser.parse_args()
    try:
        if sys.platform != "darwin":
            raise Refusal("mac_required")
        candidate = CANDIDATES[args.candidate]
        runner, model = verify_assets(args.artifacts, candidate)
        with tempfile.TemporaryDirectory(dir="/private/tmp") as folder:
            results = trial(runner, model, Path(folder), legacy_pair=args.legacy_pair,
                            candidate=candidate, cpu=args.cpu)
    except Refusal as exc:
        print(json.dumps({"refused": str(exc)}))
        return 2
    except (OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException,
            TypeError, KeyError, AttributeError):
        print('{"refused":"execution_or_protocol_error"}')
        return 2
    print(json.dumps(results))
    return int(bool(results["failed"]))


if __name__ == "__main__":
    sys.exit(main())
