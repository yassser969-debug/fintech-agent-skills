"""Measure SettleTrail on synthetic data and evaluate it against ground truth.

Usage:  python benchmarks/run_benchmarks.py [--sizes 1000 10000 50000] [--out benchmarks/results]

Each size runs in a fresh subprocess so peak memory (max RSS) is measured per run.
Results are written as JSON and Markdown. Only measured values are reported.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

CHILD = r"""
import json, resource, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from settletrail import pipeline, reports, synth
from settletrail.config import load_config
from settletrail.model import Source
d = Path(sys.argv[2]); profile = sys.argv[3]; size = int(sys.argv[4]) if sys.argv[4] != "-" else None
gt = synth.generate(d, profile, seed=2026, size=size)
cfg = load_config(d / "settletrail.toml")
paths = {Source(k): d / v for k, v in gt["files"].items()}
t0 = time.perf_counter(); out = pipeline.run(paths, cfg); t1 = time.perf_counter()
reports.write_all(out, d / "out", xlsx=True, html=True); t2 = time.perf_counter()
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
rss_mb = rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024
ev = synth.evaluate(out.result, gt)
excs = out.result.exceptions
print(json.dumps({"profile": profile, "orders": size, "rows": gt["counts"], "valid": out.result.valid,
  "reconcile_seconds": round(t1 - t0, 3), "reports_seconds": round(t2 - t1, 3), "peak_rss_mb": round(rss_mb, 1),
  "matches": len(out.result.matches), "exceptions": len(excs),
  "unresolved_exceptions": sum(1 for x in excs if x.status != "confirmed"), "evaluation": ev}))
"""


def hardware():
    info = {"python": platform.python_version(), "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(), "cpu_count": os.cpu_count()}
    if sys.platform == "darwin":
        try:
            info["cpu"] = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
            mem = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout.strip())
            info["memory_gb"] = round(mem / 1024**3, 1)
        except (OSError, ValueError):
            pass
    else:
        info["cpu"] = platform.processor()
    import openpyxl
    from settletrail import __version__
    info["settletrail"] = __version__
    info["openpyxl"] = openpyxl.__version__
    return info


def run_one(profile, size):
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run([sys.executable, "-c", CHILD, str(ROOT / "src"), td, profile, str(size) if size else "-"],
                           capture_output=True, text=True, timeout=3600)
        if r.returncode != 0:
            raise RuntimeError(r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", nargs="+", type=int, default=[1_000, 10_000, 50_000])
    ap.add_argument("--out", default=str(ROOT / "benchmarks" / "results"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.strftime("%Y-%m-%d")
    accuracy = [run_one(p, None) for p in ("basic", "advanced", "precision", "arabic", "adversarial")]
    perf = [run_one("large", n) for n in args.sizes]
    res = {"date": started, "hardware": hardware(), "seed": 2026, "accuracy": accuracy, "performance": perf}
    (out / "results.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    lines = [f"# Benchmark results ({started})", "",
             "Measured by `benchmarks/run_benchmarks.py` on synthetic data (seed 2026). These are not real-world results.", "",
             "## Environment", ""] + [f"- {k}: {v}" for k, v in res["hardware"].items()]
    lines += ["", "## Accuracy against synthetic ground truth", "",
              "| Profile | Valid | Confirmed pairs | False confirmations | Confirmed precision | Recall (confirmed or supported) | Payout false confirmations | Injected scenarios detected | Status correct |",
              "|---|---|---|---|---|---|---|---|---|"]
    for a in accuracy:
        tp, po, inj = a["evaluation"]["transaction_pairs"], a["evaluation"]["payout_links"], a["evaluation"]["injected_scenarios"]
        lines.append(f"| {a['profile']} | {a['valid']} | {tp['confirmed']} | {tp['false_confirmations']} | {tp['confirmed_precision']} | "
                     f"{tp['recall_confirmed_or_supported']} | {po['false_confirmations']} | {inj['detected']}/{inj['total']} | {inj['status_matches']}/{inj['total']} |")
    lines += ["", "## Performance (clean high-volume SAR data)", "",
              "| Orders | Internal rows | Provider rows | Bank rows | Reconcile (s) | Reports incl. XLSX/HTML (s) | Peak RSS (MB) | Valid |",
              "|---|---|---|---|---|---|---|---|"]
    for p in perf:
        c = p["rows"]
        lines.append(f"| {p['orders']:,} | {c['internal']:,} | {c['provider']:,} | {c['bank']:,} | {p['reconcile_seconds']} | "
                     f"{p['reports_seconds']} | {p['peak_rss_mb']} | {p['valid']} |")
    lines += ["", "Reproduce with `python benchmarks/run_benchmarks.py`. Timings vary between machines and runs.", ""]
    (out / "results.md").write_text("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
