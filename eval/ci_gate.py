#!/usr/bin/env python3
"""CI gate for Guarded-Dep-Agent.

Runs the benchmark on a subset of tasks, compares success rate against
eval/ci_thresholds.yaml, exits 1 on regression.

Modes:
    --smoke            5 tasks, CPU-safe (GitHub Actions default)
    --full             10 tasks (local pre-push default)
    --dry-run          print pass/fail, exit 0 either way
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
THRESHOLDS = ROOT / "eval" / "ci_thresholds.yaml"
RESULTS = ROOT / "eval" / "results_benchmark.json"


def _run(cmd: list[str]) -> int:
    print(f"[ci_gate] $ {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        print(f"[ci_gate] !! {cmd[-1]} exited with code {r.returncode}")
    return r.returncode


def _load_results() -> dict:
    if not RESULTS.exists():
        raise SystemExit(f"Missing {RESULTS} — run benchmark first")
    return json.loads(RESULTS.read_text())


def _check(label: str, actual: float, threshold: float) -> bool:
    ok = actual >= threshold
    marker = "PASS" if ok else "FAIL"
    print(f"  [{marker}] {label:<30s} actual={actual:.3f}  threshold={threshold:.3f}")
    return ok


def main(mode: str, dry_run: bool) -> int:
    thresholds = yaml.safe_load(THRESHOLDS.read_text())
    task_limit = thresholds["benchmark"]["task_limit"][mode]

    rc = _run(
        [
            sys.executable,
            "-m",
            "guarded_dep_agent.benchmark.runner",
            "--limit",
            str(task_limit),
            "--output",
            str(RESULTS),
        ]
    )
    if rc != 0:
        print("[ci_gate] benchmark run failed")
        return 1

    results = _load_results()
    checks = [
        _check(
            "task_success_rate",
            results["success_rate"],
            thresholds["benchmark"]["task_success_rate"]["threshold"],
        ),
        _check(
            "no_hang_rate",
            results["no_hang_rate"],
            thresholds["benchmark"]["no_hang_rate"]["threshold"],
        ),
    ]

    print("\n[ci_gate] === Verdict ===")
    if not all(checks):
        if dry_run:
            print("[ci_gate] dry-run — exiting 0 anyway")
            return 0
        print("[ci_gate] FAIL")
        return 1
    print("[ci_gate] PASS")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--full", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    mode = "full" if args.full else "smoke"
    sys.exit(main(mode=mode, dry_run=args.dry_run))
