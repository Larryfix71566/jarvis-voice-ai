#!/usr/bin/env python3
"""Offline, silent engine benchmark; use the speech service's Python environment.

One invocation is one fresh process. All model/reference paths must be local.
No service listener, production writes, audio playback, or network downloads.
JSON contains hashes/metrics, never the reference transcript or generated audio.
RTF here means wall seconds / generated audio seconds (lower is better).
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
from functools import lru_cache
import importlib.util
import importlib.metadata
import json
import os
import platform
from pathlib import Path
import statistics
import subprocess
import sys
import threading
import time


TEXTS = (
    "Good morning. Your calendar is clear until noon.",
    "The weather looks pleasant this afternoon.",
    "I have moved the card to your main display.",
    "Your timer has finished. Shall I start another?",
    "There are three items left on your list today.",
)


@lru_cache(maxsize=1)
def _usage_api():
    import ctypes

    class Usage(ctypes.Structure):
        _fields_ = [("uuid", ctypes.c_uint8 * 16), ("fields", ctypes.c_uint64 * 18)]
    lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    return ctypes, Usage, lib


def physical_footprint(pid):
    """macOS charged memory includes compressed pages and Metal allocations.

    RSS alone can be misleading under memory pressure. rusage_info_v2 is the
    public sys/resource.h layout (16-byte UUID followed by 18 uint64 fields).
    """
    if sys.platform != "darwin":
        return None
    ctypes, Usage, lib = _usage_api()
    usage = Usage()
    if lib.proc_pid_rusage(pid, 2, ctypes.byref(usage)):
        raise OSError(ctypes.get_errno(), "proc_pid_rusage failed")
    return usage.fields[7]


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


class Meter:
    """Sample root + live children; RSS counts shared pages more than once."""

    def __init__(self):
        import psutil
        self.psutil = psutil
        self.root = psutil.Process()
        self.peak = 0
        self.footprint_peak = 0
        self.footprint = None
        self.cpu = {}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def sample(self):
        total = 0
        footprint = 0 if sys.platform == "darwin" else None
        for p in [self.root, *self.root.children(recursive=True)]:
            try:
                total += p.memory_info().rss
                t = p.cpu_times()
                self.cpu[(p.pid, p.create_time())] = t.user + t.system
                if footprint is not None:
                    footprint += physical_footprint(p.pid)
            except (self.psutil.Error, OSError):
                if p.pid == self.root.pid:
                    raise
        self.peak = max(self.peak, total)
        self.footprint = footprint
        self.footprint_peak = max(self.footprint_peak, footprint or 0)
        return total

    def run(self):
        while not self.stop.wait(.01):
            self.sample()

    def begin(self):
        self.sample()
        self.cpu_start = sum(self.cpu.values())
        self.thread.start()

    def finish(self):
        self.stop.set()
        self.thread.join()
        rss = self.sample()
        return {"rss_after_bytes": rss, "peak_tree_rss_bytes": self.peak,
                "footprint_after_bytes": self.footprint,
                "peak_tree_footprint_bytes": self.footprint_peak,
                "tree_cpu_seconds": sum(self.cpu.values()) - self.cpu_start}


def metal():
    mx = sys.modules.get("mlx.core")
    if mx is None:
        return None
    return {"active_bytes": mx.get_active_memory(),
            "cache_bytes": mx.get_cache_memory(), "peak_bytes": mx.get_peak_memory()}


def percentile(values, percent):
    values = sorted(values)
    import math
    return values[max(0, math.ceil(len(values) * percent / 100) - 1)]


async def run(args):
    # Set before importing any model library. Local assets only.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    sys.path.insert(0, str(args.service_dir.resolve()))
    spec = importlib.util.spec_from_file_location(
        "efficiency_service", args.service_dir / "mortimer_speech.py")
    svc = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = svc
    spec.loader.exec_module(svc)
    report = {"voice": args.voice, "service_sha256": digest(args.service_dir / "mortimer_speech.py"),
              "benchmark_sha256": digest(__file__),
              "kokoro_sha256": digest(args.kokoro_model), "runs": [], "sample_interval_ms": 10,
              "corpus": "repeated" if args.repeat_text else "novel" if args.novel_text else "five-line-cycle",
              "cancel_after_first_pcm": args.cancel, "cpu_workers": args.cpu_workers,
              "alternate_cancel": args.alternate_cancel,
              "vary_seed": args.vary_seed, "tune": args.tune,
              "startup_all": args.startup_all, "platform": platform.platform(),
              "python": platform.python_version(),
              "packages": {name: importlib.metadata.version(name)
                           for name in ("mlx-audio", "mlx", "kokoro-onnx", "sherpa-onnx", "numpy")},
              "implementation_sha256": {p.name: digest(p) for p in sorted(args.service_dir.glob("*.py"))}}
    meter = Meter()
    meter.begin()
    start = time.perf_counter()
    kokoro = svc.KokoroEngine(args.kokoro_model, args.kokoro_voices)
    voices = svc.discover_designed_voices(args.designed_dir)
    designed = svc.DesignedVoiceEngine(voices)
    engine = designed if args.voice.startswith("designed:") else kokoro
    try:
        to_load = sorted(voices) if args.startup_all else (
            [args.voice] if engine is designed else [])
        for voice in to_load:
            if not Path(voices[voice].model).is_absolute() or not Path(voices[voice].model).is_dir():
                raise ValueError("benchmark requires a local absolute designed model directory")
            designed.warm(voice)
        while any(designed.states()[v] == "loading" for v in to_load):
            await asyncio.sleep(.01)
        for voice in to_load:
            if designed.states()[voice] != "ready":
                raise RuntimeError(f"voice load failed: {designed.states()[voice]}")
        report["load_seconds"] = time.perf_counter() - start
        report["loaded"] = {**meter.finish(), "metal": metal()}
        if engine is designed:
            v = voices[args.voice]
            report["reference_sha256"] = digest(v.ref_audio)
            report["manifest_sha256"] = digest(v.ref_audio.parent / "voice.json")
            report["model_files"] = {str(p.relative_to(v.model)): digest(p)
                                     for p in sorted(Path(v.model).rglob("*.safetensors"))}
        for index in range(args.runs):
            svc.PREVIEW_SEED = index + 1 if args.vary_seed else 1
            cancelled = args.cancel and (not args.alternate_cancel or index % 2 == 0)
            text = TEXTS[0] if args.repeat_text else TEXTS[index % len(TEXTS)]
            if args.novel_text:
                text += f" This is item {index + 1}."
            meter = Meter()
            mx = sys.modules.get("mlx.core")
            if mx is not None:
                mx.reset_peak_memory()
            meter.begin()
            start = time.perf_counter()
            first = None
            n = 0
            pcm_hash = hashlib.sha256()
            # Preview seeding is at the engine layer, with the same generator /
            # effects as live synthesis. No HTTP preview buffering is measured.
            kw = {"tune": svc.DesignedTune(args.tune, preview=True)} if engine is designed else {}
            stream = engine.stream(text, args.voice, 1.0, **kw)
            try:
                async for chunk in stream:
                    if first is None:
                        first = time.perf_counter() - start
                    n += len(chunk)
                    pcm_hash.update(chunk)
                    if cancelled:
                        break
            finally:
                cancel_start = time.perf_counter()
                await stream.aclose()
                if engine is designed and designed._turn is not None:
                    await asyncio.wait_for(asyncio.shield(designed._turn), 60)
            drain_seconds = time.perf_counter() - cancel_start
            elapsed = time.perf_counter() - start
            result = {"index": index, "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
                      "seed": svc.PREVIEW_SEED if engine is designed else None,
                      "first_pcm_seconds": first, "elapsed_seconds": elapsed,
                      "audio_seconds": n / 48000,
                      "rtf": elapsed / (n / 48000) if n and not cancelled else None,
                      "cancelled": cancelled,
                      "pcm_sha256": pcm_hash.hexdigest(), "metal": metal(), **meter.finish()}
            if cancelled:
                result["cancel_drain_seconds"] = drain_seconds
            report["runs"].append(result)
            args.output.write_text(json.dumps(report, indent=2) + "\n")
            print(json.dumps({"run": index, "first_pcm_s": first, "rtf": result["rtf"],
                              "rss_mb": result["rss_after_bytes"] / 1e6}), flush=True)
        warm = report["runs"][1:]
        report["warm_summary"] = {}
        for key in ("first_pcm_seconds", "rtf", "peak_tree_rss_bytes", "rss_after_bytes",
                    "footprint_after_bytes", "peak_tree_footprint_bytes", "tree_cpu_seconds",
                    "cancel_drain_seconds"):
            values = [r[key] for r in warm if r.get(key) is not None]
            if values:
                report["warm_summary"][key] = {"n": len(values),
                    "p50": statistics.median(values), "p95": percentile(values, 95)}
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report["warm_summary"], indent=2))
    finally:
        designed.shutdown()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--service-dir", type=Path, required=True)
    p.add_argument("--designed-dir", type=Path, required=True)
    p.add_argument("--kokoro-model", type=Path, required=True)
    p.add_argument("--kokoro-voices", type=Path, required=True)
    p.add_argument("--voice", required=True)
    p.add_argument("--runs", type=int, default=11)
    p.add_argument("--startup-all", action="store_true", help="simulate old eager loading")
    corpus = p.add_mutually_exclusive_group()
    corpus.add_argument("--repeat-text", action="store_true")
    corpus.add_argument("--novel-text", action="store_true", help="unique synthetic text per request")
    p.add_argument("--cancel", action="store_true", help="close each stream after first PCM")
    p.add_argument("--alternate-cancel", action="store_true",
                   help="with --cancel, complete every other request to check recovery")
    p.add_argument("--vary-seed", action="store_true", help="use a different reproducible seed per request")
    p.add_argument("--tune", type=json.loads, default={}, help="designed-voice settings as a JSON object")
    p.add_argument("--cpu-workers", type=int, default=0,
                   help="0..2 synthetic CPU competitors (not a real hearing/router workload)")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if args.runs < 1:
        p.error("--runs must be positive")
    if args.alternate_cancel and not args.cancel:
        p.error("--alternate-cancel requires --cancel")
    if not isinstance(args.tune, dict):
        p.error("--tune must be a JSON object")
    if not 0 <= args.cpu_workers <= 2:
        p.error("--cpu-workers must be 0, 1, or 2")
    workers = []
    try:
        for _ in range(args.cpu_workers):
            workers.append(subprocess.Popen([sys.executable, "-c",
                "import math\nwhile True:\n sum(math.sqrt(i) for i in range(100000))"]))
        asyncio.run(run(args))
    finally:
        for worker in workers:
            worker.terminate()
        for worker in workers:
            try:
                worker.wait(timeout=5)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()


if __name__ == "__main__":
    main()
