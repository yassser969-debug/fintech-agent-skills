"""Regression tests for defects found in the independent pre-release reviews (v0.1.0).

Each test reproduces a reported case with hand-checked synthetic rows. Amounts in comments are minor units.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import INTERNAL_H, bridge_lines, categories, write_csv

ROOT = Path(__file__).resolve().parents[1]
CFG = {"run": {"as_of": "2026-03-31", "settlement_lag_days": 2, "payout_lag_days": 2}}
INTERNAL_RID_H = ["record_id"] + INTERNAL_H


def statuses(out, category):
    return [x.status for x in out.result.exceptions if x.category == category]


def assert_identity(out, cur="SAR"):
    b = out.bridge[cur]
    assert b["identity_holds"] and out.result.valid


# --- financial review ---------------------------------------------------------------

def test_conflicting_payout_rows_do_not_crash_or_double_count(make_run):
    # Two payout rows share record ID X9 with different amounts; the bank received 100.00.
    out = make_run(
        [["O1", "T1", "sale", "100.00", "SAR", "2026-03-01", ""]],
        [["P1", "T1", "O1", "", "sale", "100.00", "0", "100.00", "SAR", "2026-03-01", "B1", "PO-1"],
         ["X9", "", "", "", "payout", "-100.00", "", "", "SAR", "2026-03-02", "B1", "PO-1"],
         ["X9", "", "", "", "payout", "-90.00", "", "", "SAR", "2026-03-02", "B1", "PO-1"]],
        [["2026-03-03", "PSP PO-1", "100.00", "SAR"]], CFG)
    assert_identity(out)
    lines = bridge_lines(out, "SAR")
    # internal 10000 - group not paid out 10000 + unexplained bank line 10000 = bank 10000
    assert lines[("settled_not_paid_out", "ambiguous")] == -10000
    assert lines[("unmatched_bank_line", "unexplained")] == 10000
    assert all(x.amount_minor == 0 for x in out.result.exceptions if x.category == "conflicting_records")


def test_partial_payout_failure_books_only_the_failed_amount(make_run):
    out = make_run(
        [["O1", "T1", "sale", "100.00", "SAR", "2026-03-01", ""]],
        [["P1", "T1", "O1", "", "sale", "100.00", "0", "100.00", "SAR", "2026-03-01", "B1", "PO-1"],
         ["P2", "", "", "", "payout", "-100.00", "", "", "SAR", "2026-03-02", "B1", "PO-1"],
         ["P3", "", "", "", "payout_failure", "40.00", "", "", "SAR", "2026-03-03", "", "PO-1"]],
        [["2026-03-04", "PSP PO-1", "60.00", "SAR"]], CFG)
    assert_identity(out)
    assert bridge_lines(out, "SAR") == {("failed_payout", "confirmed"): -4000}
    assert any(m.layer == "payout" and m.status == "confirmed" for m in out.result.matches)


def test_double_booked_sale_with_distinct_record_ids_is_not_partial_settlement(make_run):
    out = make_run(
        [["R1", "O1", "T1", "sale", "100.00", "SAR", "2026-03-01", ""],
         ["R2", "O1", "T1", "sale", "100.00", "SAR", "2026-03-01", ""]],
        [["P1", "T1", "O1", "", "sale", "100.00", "0", "100.00", "SAR", "2026-03-01", "B1", ""]],
        [], CFG, internal_h=INTERNAL_RID_H)
    assert_identity(out)
    cats = categories(out)
    assert ("possible_duplicate", "supported_unconfirmed") in cats
    assert not any(c == "partial_settlement" for c, _ in cats)


def test_fee_returned_on_refund_has_no_false_fee_difference(make_run):
    out = make_run(
        [["O1", "T1", "sale", "100.00", "SAR", "2026-03-01", "2.00"],
         ["O1", "T1R", "refund", "-50.00", "SAR", "2026-03-02", "1.00"]],
        [["P1", "T1", "O1", "", "sale", "100.00", "-2.00", "98.00", "SAR", "2026-03-01", "B1", ""],
         ["P2", "T1R", "O1", "T1", "refund", "-50.00", "1.00", "-49.00", "SAR", "2026-03-02", "B1", ""]],
        [], {**CFG, "sources": {"provider": {"fee_sign": "signed"}}})
    assert_identity(out)
    lines = bridge_lines(out, "SAR")
    assert lines[("fees_as_recorded", "confirmed")] == -100   # -200 on the sale, +100 returned on the refund
    assert not any(k[0] == "fee_difference" for k in lines)


def test_fee_difference_is_no_stronger_than_its_match(make_run):
    out = make_run(
        [["", "", "sale", "100.00", "SAR", "2026-03-01", "2.00"]],
        [["P1", "", "", "", "sale", "100.00", "-3.50", "96.50", "SAR", "2026-03-02", "B1", ""]],
        [], CFG)
    assert_identity(out)
    assert statuses(out, "fee_difference") == ["supported_unconfirmed"]
    assert bridge_lines(out, "SAR")[("fees_as_recorded", "supported_unconfirmed")] == -200


def test_contradicting_references_block_amount_matching(make_run):
    out = make_run(
        [["O1", "T1", "sale", "100.00", "SAR", "2026-03-01", ""]],
        [["P1", "T999", "O999", "", "sale", "100.00", "0", "100.00", "SAR", "2026-03-02", "B1", ""]],
        [], CFG)
    assert not out.result.matches
    assert ("missing_provider_record", "unexplained") in categories(out)


def test_order_match_with_conflicting_transaction_ids_is_not_confirmed(make_run):
    out = make_run(
        [["O1", "T1", "sale", "100.00", "SAR", "2026-03-01", ""]],
        [["P1", "T2", "O1", "", "sale", "100.00", "0", "100.00", "SAR", "2026-03-01", "B1", ""]],
        [], CFG)
    assert_identity(out)
    assert all(m.status != "confirmed" for m in out.result.matches)
    assert ("reference_conflict", "ambiguous") in categories(out)


def test_many_to_many_on_one_reference_compares_group_totals(make_run):
    out = make_run(
        [["R1", "O1", "T1", "sale", "60.00", "SAR", "2026-03-01", ""], ["R2", "O1", "T1", "sale", "40.00", "SAR", "2026-03-01", ""]],
        [["P1", "T1", "O1", "", "sale", "70.00", "0", "70.00", "SAR", "2026-03-01", "B1", ""],
         ["P2", "T1", "O1", "", "sale", "30.00", "0", "30.00", "SAR", "2026-03-01", "B1", ""]],
        [], CFG, internal_h=INTERNAL_RID_H)
    assert_identity(out)
    cats = categories(out)
    assert ("group_match", "supported_unconfirmed") in cats
    assert not any(c in ("missing_provider_record", "missing_internal_record") for c, _ in cats)


@pytest.mark.parametrize("ref,text,hit", [("PO/2026/7", "PSP PAYOUT PO/2026/7", True),
                                          ("PO/2026/7", "PSP PAYOUT PO/2026/77", False),
                                          ("PO 77", "TRANSFER PO 77 REF", True),
                                          ("PO-1", "PSP PO-12", False)])
def test_payout_reference_matching_with_separators(make_run, ref, text, hit):
    out = make_run(
        [["O1", "T1", "sale", "100.00", "SAR", "2026-03-01", ""]],
        [["P1", "T1", "O1", "", "sale", "100.00", "0", "100.00", "SAR", "2026-03-01", "B1", ref],
         ["P2", "", "", "", "payout", "-100.00", "", "", "SAR", "2026-03-01", "B1", ref]],
        [["2026-03-20", text, "100.00", "SAR"]], CFG)
    assert_identity(out)
    assert any(m.layer == "payout" and m.rule == "R3" for m in out.result.matches) is hit


# --- software and security review ------------------------------------------------------

def cli(*args, env_extra=None):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), **(env_extra or {})}
    return subprocess.run([sys.executable, "-m", "settletrail", *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env, timeout=300)


def files(tmp_path, internal_rows, internal_h=None):
    d = tmp_path / "in"
    d.mkdir(exist_ok=True)
    i = write_csv(d / "i.csv", internal_h or ["order_id", "transaction_id", "type", "currency", "date", "amount"], internal_rows)
    p = write_csv(d / "p.csv", ["transaction_id", "type", "gross", "fee", "net", "currency", "date", "batch"],
                  [["T1", "sale", "100.00", "0", "100.00", "SAR", "2026-03-01", "B1"]])
    b = write_csv(d / "b.csv", ["date", "description", "amount", "currency"], [["2026-03-02", "X", "1.00", "SAR"]])
    return ["--internal", i, "--provider", p, "--bank", b, "--as-of", "2026-03-31"]


def test_ragged_row_is_excluded_not_misread(tmp_path):
    args = files(tmp_path, [["O1", "T1", "sale", "SAR", "2026-03-01", "100.00"]])
    i = Path(args[1])
    i.write_text(i.read_text(encoding="utf-8") + "O2,T2,sale,SAR,2026-03-01,1,731.77\n", encoding="utf-8")
    r = cli("validate", *args)
    rep = json.loads(r.stdout)
    assert rep["internal"]["excluded_rows"] == 1
    assert any(x["code"] == "ragged_row" for x in rep["internal"]["issues"])


def test_source_with_every_row_excluded_is_an_error(tmp_path):
    args = files(tmp_path, [["O1", "T1", "sale", "SAR", "2026-03-01", "twelve"]])
    r = cli("reconcile", *args, "--out", tmp_path / "o")
    assert r.returncode == 1 and "were excluded" in r.stderr


def test_too_many_rejected_rows_make_the_run_invalid(tmp_path):
    rows = [["O1", "T1", "sale", "SAR", "2026-03-01", "100.00"]] + [[f"O{k}", f"T{k}", "sale", "SAR", "2026-03-01", "x"] for k in range(2, 5)]
    r = cli("reconcile", *files(tmp_path, rows), "--out", tmp_path / "o", "--quiet")
    assert r.returncode == 2
    s = json.loads((tmp_path / "o" / "summary.json").read_text(encoding="utf-8"))
    assert s["valid"] is False


def test_stale_outputs_are_removed_when_a_later_run_stops(tmp_path):
    out = tmp_path / "o"
    args = files(tmp_path, [["O1", "T1", "sale", "SAR", "2026-03-01", "100.00"]])
    assert cli("reconcile", *args, "--out", out, "--quiet").returncode == 0
    assert (out / "summary.json").exists()
    amb = files(tmp_path, [["O1", "T1", "sale", "SAR", "01/03/2026", "100.00"], ["O2", "T2", "sale", "SAR", "02/03/2026", "5.00"]])
    r = cli("reconcile", *amb, "--out", out)
    assert r.returncode == 3
    assert sorted(p.name for p in out.iterdir()) == ["clarification.json"]


def test_usage_error_exits_1_not_2():
    assert cli("reconcile").returncode == 1


def test_out_path_that_is_a_file_is_a_clean_error(tmp_path):
    f = tmp_path / "file"
    f.write_text("x", encoding="utf-8")
    r = cli("reconcile", *files(tmp_path, [["O1", "T1", "sale", "SAR", "2026-03-01", "100.00"]]), "--out", f)
    assert r.returncode == 1 and r.stderr.startswith("error:") and "Traceback" not in r.stderr


def test_control_characters_do_not_break_the_workpaper(tmp_path):
    args = files(tmp_path, [["O1", "T1\x0b", "sale", "SAR", "2026-03-01", "100.00"]])
    r = cli("reconcile", *args, "--out", tmp_path / "o", "--quiet")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "o" / "workpaper.xlsx").exists()


def test_huge_cell_is_a_clean_error_or_row_error(tmp_path):
    args = files(tmp_path, [["O1", "T" * 200_000, "sale", "SAR", "2026-03-01", "100.00"]])
    r = cli("validate", *args)
    assert "Traceback" not in r.stderr


def test_amounts_beyond_supported_range_are_rejected_not_rounded(tmp_path):
    args = files(tmp_path, [["O1", "T1", "sale", "SAR", "2026-03-01", "100.00"],
                            ["O2", "T2", "sale", "SAR", "2026-03-01", "1234567890123456789012345678.99"]])
    rep = json.loads(cli("validate", *args).stdout)
    assert rep["internal"]["excluded_rows"] == 1


def test_one_unreadable_date_excludes_only_its_row(tmp_path):
    rows = [["O1", "T1", "sale", "SAR", "13/03/2026", "100.00"], ["O2", "T2", "sale", "SAR", "14/03/2026", "5.00"],
            ["O3", "T3", "sale", "SAR", "not a date", "5.00"]]
    rep = json.loads(cli("validate", *files(tmp_path, rows)).stdout)
    assert rep["internal"]["events"] == 2 and rep["internal"]["excluded_rows"] == 1


def test_validate_prints_arabic_under_a_legacy_console_encoding(tmp_path):
    args = files(tmp_path, [["O1", "T1", "sale", "SAR", "2026-03-01", "100.00"]],
                 internal_h=["رقم الطلب", "transaction_id", "type", "currency", "date", "amount"])
    r = cli("validate", *args, env_extra={"PYTHONIOENCODING": "cp1252"})
    assert r.returncode == 0, r.stderr


def test_scenario_exclude_records_must_be_a_list(tmp_path):
    from settletrail.config import ConfigError
    from settletrail.pipeline import load_scenario
    p = tmp_path / "s.toml"
    p.write_text('name = "x"\nexclude_records = "INT-1"\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_scenario(p)


def test_generate_rejects_non_positive_size(tmp_path):
    r = cli("generate", "--size", "-5", "--out", tmp_path / "g")
    assert r.returncode == 1 and "Traceback" not in r.stderr
