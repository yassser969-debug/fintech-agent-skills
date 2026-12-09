"""End-to-end command-line tests (run in a subprocess, as a user would)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def cli(*args, cwd=None):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    return subprocess.run([sys.executable, "-m", "settletrail", *map(str, args)], capture_output=True, text=True,
                          env=env, cwd=cwd, timeout=300)


def example_args(name):
    d = EXAMPLES / name
    prov = next(p for p in (d / "provider.csv", d / "provider.xlsx") if p.exists())
    return ["--internal", d / "internal.csv", "--provider", prov, "--bank", d / "bank.csv", "--config", d / "settletrail.toml"]


@pytest.mark.parametrize("name", ["basic", "advanced", "synthetic-data/precision", "synthetic-data/arabic",
                                  "synthetic-data/adversarial"])
def test_reconcile_examples(tmp_path, name):
    r = cli("reconcile", *example_args(name), "--out", tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    for f in ("summary.json", "bridge.csv", "exceptions.csv", "exceptions.json", "matches.csv", "review_queue.csv",
              "evidence_graph.json", "data_quality.json", "manifest.json", "workpaper.xlsx", "report.html"):
        assert (tmp_path / f).exists(), f
    s = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert s["valid"] is True


def test_example_outputs_are_reproducible(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    assert cli("reconcile", *example_args("basic"), "--out", a, "--quiet").returncode == 0
    assert cli("reconcile", *example_args("basic"), "--out", b, "--quiet").returncode == 0
    ma, mb = (json.loads((d / "manifest.json").read_text(encoding="utf-8")) for d in (a, b))
    assert ma["reproducible"] == mb["reproducible"]
    assert ma["outputs"] == mb["outputs"]


def test_clarification_exit_code(tmp_path):
    (tmp_path / "i.csv").write_text("order_id,type,amount,currency,date\nA,sale,1.00,USD,01/03/2026\nB,sale,1.00,USD,02/03/2026\n")
    (tmp_path / "p.csv").write_text("id,type,gross,currency,date\n")
    (tmp_path / "b.csv").write_text("date,amount,currency\n")
    r = cli("reconcile", "--internal", tmp_path / "i.csv", "--provider", tmp_path / "p.csv", "--bank", tmp_path / "b.csv",
            "--out", tmp_path / "out")
    assert r.returncode == 3, r.stderr
    q = json.loads((tmp_path / "out" / "clarification.json").read_text(encoding="utf-8"))
    assert q["field"] == "transaction_date" and "%d/%m/%Y" in q["options"]
    assert not (tmp_path / "out" / "summary.json").exists()     # no misleading partial result


def test_missing_file_is_a_clear_error(tmp_path):
    r = cli("reconcile", "--internal", tmp_path / "nope.csv", "--provider", tmp_path / "nope.csv",
            "--bank", tmp_path / "nope.csv", "--out", tmp_path / "out")
    assert r.returncode == 1 and "error:" in r.stderr and "Traceback" not in r.stderr


def test_bad_config_is_rejected(tmp_path):
    (tmp_path / "c.toml").write_text("[run]\nmatch_window_dayz = 3\n")
    r = cli("reconcile", *example_args("basic")[:6], "--config", tmp_path / "c.toml", "--out", tmp_path / "o")
    assert r.returncode == 1 and "match_window_dayz" in r.stderr


def test_demo_and_generate(tmp_path):
    r = cli("demo", "--out", tmp_path / "demo")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "demo" / "output" / "workpaper.xlsx").exists()
    r = cli("generate", "--profile", "adversarial", "--out", tmp_path / "gen")
    assert r.returncode == 0 and (tmp_path / "gen" / "ground_truth.json").exists()


def test_validate_command(tmp_path):
    r = cli("validate", *example_args("synthetic-data/adversarial"))
    assert r.returncode == 0
    rep = json.loads(r.stdout)
    assert rep["internal"]["excluded_rows"] == 2


def test_scenario_does_not_touch_baseline(tmp_path):
    base = tmp_path / "base"
    assert cli("reconcile", *example_args("basic"), "--out", base, "--quiet").returncode == 0
    before = (base / "manifest.json").read_text(encoding="utf-8")
    gt = json.loads((EXAMPLES / "basic" / "ground_truth.json").read_text(encoding="utf-8"))
    bank_line = next(e["records"][0] for e in gt["expected"] if e["category"] == "unmatched_bank_line")
    (tmp_path / "s.toml").write_text(f'name = "exclude bank line"\nexclude_records = ["{bank_line}"]\n')
    r = cli("scenario", *example_args("basic"), "--scenario", tmp_path / "s.toml", "--out", tmp_path / "scen", "--quiet")
    assert r.returncode == 0, r.stderr
    s = json.loads((tmp_path / "scen" / "summary.json").read_text(encoding="utf-8"))
    assert s["label"].startswith("HYPOTHETICAL")
    change = s["scenario"]["comparison"]["SAR"]["line_changes"]
    assert [(c["category"], c["change_minor"]) for c in change] == [("unmatched_bank_line", -41200)]
    assert (base / "manifest.json").read_text(encoding="utf-8") == before
    # unknown record IDs are refused rather than silently ignored
    (tmp_path / "bad.toml").write_text('name = "x"\nexclude_records = ["BNK-999999"]\n')
    r = cli("scenario", *example_args("basic"), "--scenario", tmp_path / "bad.toml", "--out", tmp_path / "x")
    assert r.returncode == 1
