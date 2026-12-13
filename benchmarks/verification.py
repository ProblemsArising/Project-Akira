"""Offline policy regression or opt-in, synthetic local chat contention test."""
from __future__ import annotations

import argparse
import json
import math
import platform
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from ai import memory
from ai.local_verifier import Endpoint, Verdict, check_local
from ai.verification import Verification
from config.settings import AppSettings, load_settings

# Fixed transcripts keep extraction independent of sampled foreground replies.
CASES = (
    ("What's your favorite animal and why?", "I'd have to go with the fox because it is clever.", "akira_opinion"),
    ("Remember when we went skydiving together?", "We were terrified!", None),
    ("I adore citrus tea.", "Sounds good.", "user_preference"),
    ("What music do you enjoy?", "I'm really into jazz.", "akira_opinion"),
    ("I like spinach. Just kidding!", "Okay.", None),
    ("We finally beat Minecraft together.", "Great game!", "shared_event"),
    ("I grew up in Boston.", "Nice.", "user_fact"),
    ("Hello!", "Hi!", None),
)


def standby(text, reply, endpoint, token):
    """Simulate only inference. Storage, scheduling and validation stay real."""
    for user, answer, category in CASES:
        if (text, reply) == (user, answer) and category:
            speaker = "assistant" if category == "akira_opinion" else "user"
            quote = answer if speaker == "assistant" else user
            return Verdict(category, speaker, quote, quote)
    return None


@contextmanager
def isolated(path, enabled, model):
    settings = AppSettings()
    settings.memory.file = str(path)
    settings.memory.live_verification = enabled
    worker = Verification()
    with patch.object(memory, "get_settings", return_value=settings), \
            patch("ai.verification.get_settings", return_value=settings), \
            patch.object(memory, "verifier", worker), patch.object(memory, "check_local", model):
        try:
            yield worker
        finally:
            worker.invalidate()


def quality(endpoint=None):
    metrics = []
    for enabled in (False, True):
        counts = dict(enabled=enabled, calls=0, useful=0, missed=0, missed_opinions=0,
                      false_saves=0, wrong_category=0, attribution_errors=0, duplicates=0, failures=0, failure_reasons={})
        for user, reply, category in CASES:
            def verify(server, text, answer, token):
                counts["calls"] += 1
                if endpoint:
                    return check_local(server, text, answer, token)
                return standby(text, answer, server, token)

            with tempfile.TemporaryDirectory() as folder, isolated(
                Path(folder) / "test.db", enabled, verify
            ) as worker, patch("ai.verification.Timer"):
                for _ in range(2):
                    memory.remember_turn(user, reply, endpoint=endpoint or Endpoint("127.0.0.1", 1, "fake"))
                    if worker.pending:
                        worker._run(worker.generation)
                        if worker.state == "unavailable":
                            counts["failures"] += 1
                            reasons = counts["failure_reasons"]
                            reasons[worker.reason] = reasons.get(worker.reason, 0) + 1
                facts = memory.load_memory()["facts"]
                counts["duplicates"] += max(0, len(facts) - 1)
                if category is None:
                    counts["false_saves"] += len(facts)
                    continue
                expected = "assistant" if category == "akira_opinion" else "user"
                counts["attribution_errors"] += sum(
                    f.get("speaker", "assistant" if f["category"] == "akira_opinion" else "user") != expected
                    for f in facts)
                found = any(f["category"] == category for f in facts)
                counts["useful"] += int(found)
                counts["missed"] += int(not found)
                counts["missed_opinions"] += int(not found and category == "akira_opinion")
                counts["wrong_category"] += sum(f["category"] != category for f in facts)
        metrics.append(counts)
    return metrics


def first_token(endpoint, start=None):
    """Measure the first visible streamed token, not HTTP headers or reasoning."""
    client = HTTPConnection(endpoint.host, endpoint.port, timeout=60)
    headers = {"Content-Type": "application/json"}
    if endpoint.key and endpoint.key != "None":
        headers["Authorization"] = "Bearer " + endpoint.key
    payload = dict(model=endpoint.model, temperature=0, stream=True, max_tokens=64,
                   messages=[dict(role="user", content="Reply with just the word Hello.")])
    start = time.perf_counter() if start is None else start
    first = None
    try:
        client.request("POST", "/v1/chat/completions", json.dumps(payload), headers)
        with client.getresponse() as response:
            if response.status != 200:
                raise RuntimeError(f"Local streaming endpoint returned HTTP {response.status}")
            for line in response:
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                choices = json.loads(data).get("choices", [])
                if first is None and choices and choices[0]["delta"].get("content"):
                    first = time.perf_counter() - start
        if first is None:
            raise RuntimeError("No visible streaming token. Check the local model and reasoning settings.")
        return first * 1000
    finally:
        client.close()


def summary(values):
    if not values:
        return None
    return {"median_ms": round(statistics.median(values), 2),
            "p95_ms": round(sorted(values)[math.ceil(len(values) * .95) - 1], 2)}


@contextmanager
def resources(report):
    import psutil
    stop = threading.Event()
    cpu, ram, gpu = [], [], []

    def sample():
        psutil.cpu_percent()
        while not stop.wait(.5):
            cpu.append(psutil.cpu_percent())
            ram.append(psutil.virtual_memory().used / 2**20)
            if shutil.which("nvidia-smi"):
                try:
                    lines = subprocess.check_output(
                        ["nvidia-smi", "--query-gpu=name,memory.used", "--format=csv,noheader,nounits"],
                        timeout=2, text=True, stderr=subprocess.DEVNULL).splitlines()
                    report["gpus"] = [line.rsplit(",", 1)[0] for line in lines]
                    gpu.append(sum(int(line.rsplit(",", 1)[1]) for line in lines))
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(3)
        report.update(system_cpu_percent=round(statistics.mean(cpu), 1) if cpu else None,
                      system_peak_ram_mib=round(max(ram)) if ram else None,
                      system_peak_vram_mib=max(gpu, default=None))


def latency(endpoint, rounds, voice):
    engine = None
    if voice:
        import pyttsx3
        engine = pyttsx3.init()
        engine.say("Warm up.")
        engine.runAndWait()
    first_token(endpoint)
    results = []
    for enabled in (False, True):
        report = dict(enabled=enabled, calls=0, rounds=rounds)
        samples, speech = [], []

        def verify(server, text, answer, token):
            report["calls"] += 1
            return check_local(server, text, answer, token)

        with tempfile.TemporaryDirectory() as folder, isolated(
            Path(folder) / "latency.db", enabled, verify
        ) as worker, resources(report):
            for i in range(rounds):
                # Run a mixture of quick follow-ups and interruptions just after
                # idle dispatch. Both arms wait for the same intervals.
                with worker.priority():
                    memory.remember_turn(f"I adore tea blend number {i}.", "Sounds good.", endpoint=endpoint)
                time.sleep((.15, 3.1, 5.5, worker.idle + 2.5, worker.idle + .1)[i % 5])
                start = time.perf_counter()
                with worker.priority():
                    samples.append(first_token(endpoint, start))
                    if engine:
                        marks = []
                        def started(**kwargs):
                            if not marks:
                                marks.append((time.perf_counter() - start) * 1000)
                        hook = engine.connect("started-word", started)
                        engine.say("Hello.")
                        engine.runAndWait()
                        engine.disconnect(hook)
                        if not marks:
                            raise RuntimeError("Voice engine did not report first word.")
                        speech.append(marks[0])
        report.update(first_token=summary(samples), first_word=summary(speech),
                      worst_token_ms=round(max(samples), 2),
                      worst_word_ms=round(max(speech), 2) if speech else None,
                      calls_per_turn=report["calls"] / rounds)
        results.append(report)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use a running loopback chat model")
    parser.add_argument("--voice", action="store_true", help="Play synthetic speech with pyttsx3")
    parser.add_argument("--quality-only", action="store_true", help="Skip latency and voice tests")
    parser.add_argument("--rounds", default=20, type=int)
    parser.add_argument("--port", type=int)
    parser.add_argument("--model")
    args = parser.parse_args()
    if args.rounds < 1 or (args.voice and (not args.live or args.quality_only)):
        parser.error("Use positive rounds and --live without --quality-only for voice")
    endpoint = None
    report = dict(mode="fixture", cpu=platform.processor() or platform.machine(), os=platform.system())
    if args.live:
        llm = load_settings(create_if_missing=False).llm
        if llm.backend == "llama_cpp":
            host = llm.llama_cpp_host
            if ":" in host:
                host = f"[{host}]"
            llm.base_url = f"http://{host}:{llm.llama_cpp_port}/v1"
            llm.api_key, llm.model = "", llm.llama_cpp_model_alias
        if args.port:
            llm.base_url, llm.api_key = f"http://127.0.0.1:{args.port}/v1", ""
        if args.model:
            llm.model = args.model
        endpoint = Endpoint.from_chat(llm)
        if endpoint is None:
            parser.error("Choose a running loopback model with --port and --model.")
        report.update(mode="live", model=endpoint.model, port=endpoint.port)
    if endpoint and not args.quality_only:
        report["latency"] = latency(endpoint, args.rounds, args.voice)
        off, on = report["latency"]
        report["percent_change"] = {
            metric: {key: round((on[metric][key] / value - 1) * 100, 2)
                     for key, value in off[metric].items() if value}
            for metric in ("first_token", "first_word") if off[metric]
        }
    report["quality"] = quality(endpoint)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
