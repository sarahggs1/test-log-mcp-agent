"""Synthetic nightly test campaigns for a fictitious set-top box with a voice assistant.

Each run executes the same suite on one test bench (in several countries) with one firmware
version and writes one JSON line per test. Four kinds of problems are injected, and their ground
truth is saved so a triage (by a human, a script or an AI agent) can be scored:
- a product regression: the "volume" intent tests fail from firmware 3.2.0;
- a flaky test: wake-word detection in a noisy room fails at random;
- a bench-specific issue: HDMI-CEC tests time out on one bench only;
- an infrastructure problem: the bench controller is unreachable during one run.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np

BENCHES = ["bench-FR-01", "bench-TN-02", "bench-PT-03", "bench-BR-04"]
FIRMWARES = ["3.1.0", "3.1.1", "3.2.0", "3.2.1"]
TESTS = {
    "boot.cold_start": "boot", "boot.warm_start": "boot",
    "voice.wake_word.quiet_room": "voice", "voice.wake_word.noisy_room": "voice",
    "voice.intent.channel_change": "voice", "voice.intent.volume_up": "voice", "voice.intent.volume_down": "voice",
    "voice.intent.search_movie": "voice", "voice.intent.multilingual_pt": "voice",
    "audio.speaker_output": "audio", "audio.mic_array_calibration": "audio",
    "video.4k_playback": "video", "video.hdmi_cec_power": "video", "video.hdmi_cec_input": "video",
    "network.wifi_reconnect": "network", "network.ota_update_check": "network",
}

GROUND_TRUTH = {
    "regression": {"tests": ["voice.intent.volume_up", "voice.intent.volume_down"], "since_firmware": "3.2.0"},
    "flaky": {"tests": ["voice.wake_word.noisy_room"]},
    "bench_issue": {"tests": ["video.hdmi_cec_power", "video.hdmi_cec_input"], "bench": "bench-BR-04"},
    "infrastructure": {"run": None},  # filled in by generate()
}


def _line(run, t, status, duration, message=None, log=None):
    return {"run_id": run["run_id"], "date": run["date"], "bench": run["bench"], "firmware": run["firmware"],
            "test": t, "component": TESTS[t], "status": status, "duration_s": round(duration, 2),
            "message": message, "log": log}


def generate(out: Path, nights: int = 14, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    out.mkdir(parents=True, exist_ok=True)
    runs, k = [], 0
    infra_run = None
    for n in range(nights):
        fw = FIRMWARES[min(n // 4, len(FIRMWARES) - 1)]
        for bench in BENCHES:
            k += 1
            run = {"run_id": f"R{k:03d}", "date": (date(2026, 11, 2) + timedelta(days=n)).isoformat(), "bench": bench, "firmware": fw}
            infra = n == 9 and bench == "bench-TN-02"
            if infra:
                infra_run = run["run_id"]
            lines = []
            for i, t in enumerate(TESTS):
                d = float(rng.gamma(4, 3))
                if infra and i >= 5:
                    lines.append(_line(run, t, "error", 30.0, "ConnectionRefusedError: bench controller 10.0.3.12:5000 unreachable",
                                       "[infra] retry 3/3 failed; session aborted"))
                elif t.startswith("voice.intent.volume") and fw >= "3.2.0":
                    lines.append(_line(run, t, "fail", d, "AssertionError: expected intent 'volume_up' got 'none' (confidence 0.21)"
                                       if t.endswith("up") else "AssertionError: expected intent 'volume_down' got 'none' (confidence 0.18)",
                                       "nlu: slot 'volume' missing from grammar v42"))
                elif t == "voice.wake_word.noisy_room" and rng.random() < 0.3:
                    lines.append(_line(run, t, "fail", d, f"TimeoutError: wake word not detected within 3.0 s (SNR {rng.uniform(2, 6):.1f} dB)",
                                       "kws: score below threshold"))
                elif t.startswith("video.hdmi_cec") and bench == "bench-BR-04":
                    lines.append(_line(run, t, "fail", 10.0, f"TimeoutError: no CEC acknowledge from TV after 10 s (logical address {rng.integers(0, 5)})",
                                       "cec: tx retries exhausted"))
                else:
                    lines.append(_line(run, t, "pass", d))
            (out / f"{run['run_id']}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            runs.append(run)
    truth = json.loads(json.dumps(GROUND_TRUTH))
    truth["infrastructure"]["run"] = infra_run
    (out / "runs.json").write_text(json.dumps(runs, indent=1), encoding="utf-8")
    (out / "ground_truth.json").write_text(json.dumps(truth, indent=1), encoding="utf-8")
    return truth
