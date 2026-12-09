#!/usr/bin/env python3
"""CI gate — run the evaluation pipeline and fail if any metric regresses.

Compares live metrics against thresholds in eval/ci_thresholds.yaml.

Modes:
    --retrieval-only    run retrieval eval only (fast, no generation cost)
    --full              run retrieval + generation + judge (~3 min, ~$0.01)
    --dry-run           print pass/fail without exiting non-zero

Usage:
    python3 eval/ci_gate.py --retrieval-only
    python3 eval/ci_gate.py --full
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
THRESHOLDS = ROOT / "eval" / "ci_thresholds.yaml"


def _run(cmd: list[str]) -> int:
    print(f"[ci_gate] $ {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print(f"[ci_gate] !! {cmd[1]} exited with code {result.returncode}")
    return result.returncode


def _load_retrieval_results() -> dict:
    p = ROOT / "eval" / "results_retrieval.json"
    if not p.exists():
        raise SystemExit(f"Missing {p} — run eval/run_eval.py first")
    return json.loads(p.read_text())["aggregate"]


def _load_generation_summary() -> dict:
    p = ROOT / "eval" / "generation_results.json"
    if not p.exists():
        raise SystemExit(f"Missing {p} — run eval/generate.py first")
    return json.loads(p.read_text())["summary"]


def _check(label: str, actual: float, threshold: float, observed_ref: float) -> bool:
    ok = actual >= threshold
    marker = "PASS" if ok else "FAIL"
    delta_now = actual - threshold
    delta_ref = actual - observed_ref
    print(
        f"  [{marker}] {label:<35s} "
        f"actual={actual:.3f}  threshold={threshold:.3f}  "
        f"headroom={delta_now:+.3f}  vs_baseline={delta_ref:+.3f}"
    )
    return ok


def _check_gpu_available() -> bool:
    """Return True if GPU has enough free VRAM. Warn if not."""
    try:
        import subprocess

        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode != 0:
            return True  # can't check, assume ok
        used, total = (int(x.strip()) for x in out.stdout.strip().split(","))
        free = total - used
        if free < 3000:  # 3 GB threshold
            print(
                f"[ci_gate] WARN: GPU has only {free} MB free (used {used}/{total}). "
                f"Model loading may fail. Consider `nvidia-smi` and killing stale processes."
            )
            return False
        return True
    except FileNotFoundError:
        return True  # nvidia-smi not available; assume CPU
    except Exception:
        return True  # don't block on check failure


def main(retrieval_only: bool, dry_run: bool) -> int:
    thresholds = yaml.safe_load(THRESHOLDS.read_text())
    _check_gpu_available()

    # ---- Retrieval ----
    print("\n[ci_gate] === Retrieval ===")
    rc = _run(
        [
            sys.executable,
            "eval/run_eval.py",
            "--quiet",
            "--output",
            "eval/results_retrieval.json",
        ]
    )
    if rc != 0:
        print("[ci_gate] run_eval.py failed")
        return 1

    agg = _load_retrieval_results()
    rrf = agg["RRF"]
    rrf_rr = agg["RRF + Reranker"]

    rrf_cfg = thresholds["retrieval"]["rrf"]["recall_at_5"]
    rrk_cfg = thresholds["retrieval"]["rrf_reranker"]["mrr"]

    checks = []
    checks.append(
        _check(
            "RRF Recall@5",
            rrf["recall@5"],
            rrf_cfg["threshold"],
            rrf_cfg["observed"],
        )
    )
    checks.append(
        _check(
            "RRF+Reranker MRR",
            rrf_rr["mrr"],
            rrk_cfg["threshold"],
            rrk_cfg["observed"],
        )
    )

    # ---- Generation (optional) ----
    if not retrieval_only:
        print("\n[ci_gate] === Generation ===")
        rc = _run([sys.executable, "eval/generate.py"])
        if rc != 0:
            print("[ci_gate] generate.py failed")
            return 1

        summary = _load_generation_summary()

        # Re-derive faithfulness from judge results
        rc = _run([sys.executable, "eval/judge.py"])
        if rc != 0:
            print("[ci_gate] judge.py failed")
            return 1

        judge_path = ROOT / "eval" / "judge_results.json"
        judge_data = json.loads(judge_path.read_text())
        faithful = sum(1 for r in judge_data if r["faithfulness"])
        faithfulness = faithful / len(judge_data)

        gen_th = thresholds["generation"]
        checks.append(
            _check(
                "Faithfulness",
                faithfulness,
                gen_th["faithfulness"]["threshold"],
                gen_th["faithfulness"]["observed"],
            )
        )
        checks.append(
            _check(
                "Abstention accuracy",
                summary["abstention_accuracy"] or 0.0,
                gen_th["abstention_accuracy"]["threshold"],
                gen_th["abstention_accuracy"]["observed"],
            )
        )

    # ---- Verdict ----
    print("\n[ci_gate] === Verdict ===")
    failed = [i for i, ok in enumerate(checks) if not ok]
    if failed:
        print(f"[ci_gate] {len(failed)} check(s) FAILED")
        if dry_run:
            print("[ci_gate] dry-run — exiting 0 anyway")
            return 0
        return 1
    print(f"[ci_gate] all {len(checks)} checks passed")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument(
        "--retrieval-only",
        action="store_true",
        help="skip generation + judge (fast, no DeepSeek cost)",
    )
    p.add_argument(
        "--full",
        action="store_true",
        help="run retrieval + generation + judge (default behavior; flag kept for clarity)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="print results but exit 0 even on failure",
    )
    args = p.parse_args()
    retrieval_only = args.retrieval_only and not args.full
    sys.exit(main(retrieval_only=retrieval_only, dry_run=args.dry_run))
