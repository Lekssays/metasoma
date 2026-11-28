#!/usr/bin/env python3
"""
Backward-compatible entry point delegating to the leakage-free R2 pipeline
(training/run_experiments.py).

NOTE: The original train_v2.py suffered from cross-dataset timestamp sorting
and combined train/test feature normalization (identified during ACM TOPS R2
review). It has been replaced by the strictly leakage-free pipeline in
training/leakage_free_data.py and training/run_experiments.py, verified by
tests/test_no_leakage.py.
"""
import os
import subprocess
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RUNNER = os.path.join(REPO_ROOT, "training/run_experiments.py")

MAP = {
    "in_distribution": "indist_all",
    "cross_dataset": "transfer_iot23",
    "combined": "indist_all",
    "core_kitsune": "core_kitsune",
    "baselines_kitsune": "baselines_kitsune",
    "gossip_freq": "gossip_freq",
    "transfer_lofo": "transfer_lofo",
}


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else "in_distribution"
    extra = sys.argv[2:]
    if arg == "all":
        suites = ["core_kitsune", "baselines_kitsune", "indist_all", "gossip_freq", "transfer_lofo", "transfer_iot23"]
    elif arg in MAP:
        suites = [MAP[arg]]
    else:
        print(f"Unknown experiment '{arg}'. Valid: {', '.join(list(MAP.keys()) + ['all'])}")
        sys.exit(1)

    for s in suites:
        cmd = [sys.executable, RUNNER, s] + extra
        print(f"[train_v2 -> leakage-free R2 pipeline] Running: {' '.join(cmd)}", flush=True)
        subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
