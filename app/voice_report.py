"""Optional desktop diagnostics. Keep only timings and counters, never chat content."""
from __future__ import annotations

import json
import math
import os
import statistics
import sys
import threading
import time
from collections import Counter, defaultdict, deque
from contextlib import contextmanager
from pathlib import Path


active: VoiceReport | None = None


def resident_mib():
    """Current process working set. No model-server children or GPU allocations."""
    try:
        if sys.platform == "win32":
            import ctypes as ct
            from ctypes import wintypes as wt

            class Counters(ct.Structure):
                _fields_ = [("size", wt.DWORD), ("faults", wt.DWORD),
                            ("peak", ct.c_size_t), ("working", ct.c_size_t),
                            ("other", ct.c_size_t * 6)]

            counters = Counters()
            size = counters.size = ct.sizeof(counters)
            if ct.windll.psapi.GetProcessMemoryInfo(ct.c_void_p(-1), ct.byref(counters), size):
                return round(counters.working / 2**20, 1)
        elif sys.platform == "linux":
            pages = int(Path("/proc/self/statm").read_text().split()[1])
            return round(pages * os.sysconf("SC_PAGE_SIZE") / 2**20, 1)
    except (AttributeError, OSError, ValueError, IndexError):
        pass
    return None


def distribution(values):
    ordered = sorted(values)
    return {
        "samples": len(values),
        "median_ms": round(statistics.median(ordered), 1),
        "p95_ms": round(ordered[math.ceil(len(ordered) * .95) - 1], 1),
        "max_ms": round(ordered[-1], 1),
    }


class VoiceReport:
    def __init__(self):
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.cpu = time.process_time()
        self.counts = Counter()
        self.times = defaultdict(lambda: deque(maxlen=4096))
        self.resources = deque(maxlen=720)
        self.turn = self.reply = self.candidate = None
        self.duplex = None

    def sample(self):
        now, cpu = time.monotonic(), time.process_time()
        previous = self.resources[-1]["seconds"] if self.resources else 0
        elapsed = now - self.started
        self.resources.append({
            "seconds": round(elapsed, 3),
            "process_cpu_percent_one_core": round(100 * (cpu - self.cpu) / max(.001, elapsed - previous), 2),
            "working_set_mib": resident_mib(),
            "python_threads": threading.active_count(),
        })
        self.cpu = cpu

    def monitor(self, stop):
        while not stop.wait(10):
            self.sample()

    def activity(self):
        with self.lock:
            self.candidate = time.monotonic()
            self.counts["interruption_candidates"] += 1

    def rejected(self):
        with self.lock:
            self.counts["rejected_final_transcripts"] += 1
            self.candidate = None

    def transcribe(self, transcriber, audio_file):
        start = time.monotonic()
        result = transcriber(audio_file)
        with self.lock:
            self.times["final_transcription"].append((time.monotonic() - start) * 1000)
        return result

    def observe(self, name, data):
        with self.lock:
            now = time.monotonic()
            if name == "chat.started":
                self.turn = now if data.get("source") == "voice" else None
                self.reply = None
                if self.turn is not None:
                    self.counts["voice_turns"] += 1
            elif name == "chat.reply_ready" and self.turn is not None:
                self.reply = now
                self.times["request_to_reply"].append((now - self.turn) * 1000)
            elif name in ("avatar.lipsync.started", "avatar.lipsync.text") and self.reply is not None:
                self.times["reply_to_playback_dispatch"].append((now - self.reply) * 1000)
                self.reply = None
            elif name in ("chat.completed", "chat.interrupted", "chat.failed"):
                self.turn = self.reply = None
                if name == "chat.failed":
                    self.counts["chat.failed"] += 1
            elif name == "voice.state" and data.get("state") == "interrupted" and self.candidate is not None:
                self.counts["interruptions"] += 1
                self.times["activity_threshold_to_interrupt"].append((now - self.candidate) * 1000)
                self.candidate = None
            elif name in ("voice.command", "voice.merged", "voice.transcription.empty"):
                self.counts[name] += 1

    def snapshot(self):
        with self.lock:
            return {
                "duration_seconds": round(time.monotonic() - self.started, 2),
                "duplex": self.duplex,
                "counts": dict(self.counts),
                "timings": {key: distribution(values) for key, values in self.times.items() if values},
                "resources": list(self.resources),
            }


@contextmanager
def session(path):
    global active
    if path is None:
        yield
        return
    try:
        output = Path(path).open("x", encoding="utf-8")
    except OSError as error:
        from app.desktop import DesktopLaunchError
        raise DesktopLaunchError(f"Choose a new writable voice report path. {error}") from error
    with output:
        report = VoiceReport()
        stop = threading.Event()
        worker = threading.Thread(target=report.monitor, args=(stop,), daemon=True, name="VoiceReport")
        active = report
        worker.start()
        try:
            yield
        finally:
            active = None
            stop.set()
            worker.join()
            report.sample()
            json.dump(report.snapshot(), output, indent=2)
