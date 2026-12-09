"""Excel workpaper. Amounts are numeric cells in major units with currency-specific formats.

No formulas are written; untrusted text is neutralised against formula injection.
"""

from __future__ import annotations

from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .. import money
from ..analysis import CATEGORY_LABELS
from . import safe_text

NAVY = "1F2A44"
HEADER_FILL = PatternFill("solid", fgColor=NAVY)
HEADER_FONT = Font(bold=True, color="FFFFFF")
TITLE_FONT = Font(bold=True, size=14, color=NAVY)
BOLD = Font(bold=True)
THIN = Border(bottom=Side(style="thin", color="C9CED6"))
INVALID_FILL = PatternFill("solid", fgColor="F8D7DA")


def _amount(minor, currency, table):
    if minor is None:
        return None
    return money.minor_to_decimal(minor, currency, table)


def _fmt(currency, table):
    exp = table.exponent(currency)
    return "#,##0" + ("." + "0" * exp if exp else "") + ";[Red]-#,##0" + ("." + "0" * exp if exp else "")


def _sheet(wb, title, header, rows, widths=None, amount_cols=None, currency_col=None, table=None, freeze=True):
    ws = wb.create_sheet(title)
    ws.append(header)
    for c in ws[1]:
        c.fill, c.font, c.alignment = HEADER_FILL, HEADER_FONT, Alignment(vertical="center", wrap_text=True)
    for r in rows:
        ws.append([safe_text(v) if isinstance(v, str) else v for v in r])
    if amount_cols and currency_col is not None:
        for row in ws.iter_rows(min_row=2):
            cur = row[currency_col].value
            if isinstance(cur, str) and table and table.is_known(cur):
                for ci in amount_cols:
                    row[ci].number_format = _fmt(cur, table)
    for i, w in enumerate(widths or [], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    if freeze:
        ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


def write_workpaper(out, path, summ, events):
    t = out.table
    r = out.result
    wb = Workbook()
    ws = wb.active
    ws.title = "Executive Summary"
    ws["A1"] = "SettleTrail reconciliation workpaper"
    ws["A1"].font = TITLE_FONT
    ws["A2"] = summ["label"]
    ws["A3"] = f"As of {summ['as_of']}  |  Result valid: {'YES' if summ['valid'] else 'NO - DO NOT RELY ON THIS OUTPUT'}"
    if not summ["valid"]:
        ws["A3"].fill = INVALID_FILL
    ws["A4"] = ("All figures are derived deterministically from the input files. Evidence statuses: confirmed, "
                "supported_unconfirmed, ambiguous, insufficient_evidence, unexplained.")
    ws["A4"].alignment = Alignment(wrap_text=True)
    ws.column_dimensions["A"].width = 46
    row = 6
    labels = [
        ("input_internal_total", "Internal records total"), ("internal_sales", "Internal sales"),
        ("internal_refunds", "Internal refunds"), ("provider_gross_sales", "Provider gross sales"),
        ("provider_refunds", "Provider refunds"), ("provider_chargebacks", "Chargebacks"),
        ("provider_chargeback_reversals", "Chargeback reversals"), ("provider_processing_fees", "Processing fees"),
        ("provider_adjustments", "Adjustments"), ("reserve_held", "Reserve held"), ("reserve_released", "Reserve released"),
        ("provider_net_movements", "Provider net balance movements"), ("payouts_reported", "Payouts reported by provider"),
        ("bank_total", "Bank receipts (in scope)"), ("signed_net_difference", "Signed net difference (bank - internal)"),
        ("confirmed_explained", "Explained by confirmed evidence"), ("not_confirmed", "Not confirmed (supported, ambiguous, unexplained)"),
        ("unresolved_gross_exposure", "Unresolved gross exposure (sum of |amounts|)"),
    ]
    for cur, pc in summ["per_currency"].items():
        ws.cell(row=row, column=1, value=f"Currency {cur}").font = BOLD
        row += 1
        for key, label in labels:
            ws.cell(row=row, column=1, value=label)
            v = pc.get(key)
            c = ws.cell(row=row, column=2, value=Decimal(v) if v is not None else None)
            c.number_format = _fmt(cur, t)
            row += 1
        m = pc["metrics"]
        for key, label in [("transaction_count_coverage", "Transaction-count coverage (confirmed)"),
                           ("monetary_coverage_confirmed", "Monetary coverage (confirmed)"),
                           ("monetary_coverage_including_supported", "Monetary coverage (incl. supported)"),
                           ("explained_discrepancy_coverage", "Explained discrepancy coverage")]:
            ws.cell(row=row, column=1, value=label)
            c = ws.cell(row=row, column=2, value=m[key] if m[key] is not None else "n/a (zero denominator)")
            if m[key] is not None:
                c.number_format = "0.0%"
            row += 1
        ws.cell(row=row, column=1, value="Open review items")
        ws.cell(row=row, column=2, value=m["open_review_items"])
        row += 2
    ws.column_dimensions["B"].width = 22

    bridge_rows = []
    for cur, br in out.bridge.items():
        bridge_rows.append([cur, "Internal records total", "", _amount(br["internal_total_minor"], cur, t), None, None, None, ""])
        for l in br["lines"]:
            bridge_rows.append([cur, l["label"], l["status"], _amount(l["amount_minor"], cur, t),
                                _amount(l["positive_minor"], cur, t), _amount(l["negative_minor"], cur, t), l["items"],
                                " ".join(l["exception_ids"][:30])])
        bridge_rows.append([cur, "Bank total", "", _amount(br["bank_total_minor"], cur, t), None, None, None,
                            "identity holds" if br["identity_holds"] else "IDENTITY FAILED"])
    _sheet(wb, "Reconciliation Bridge", ["Currency", "Line", "Evidence status", "Amount", "Positive items",
                                         "Negative items", "Items", "Exceptions"], bridge_rows,
           [10, 52, 22, 18, 16, 16, 8, 60], [3, 4, 5], 0, t)
    _sheet(wb, "Matched Records", ["Match", "Layer", "Rule", "Kind", "Status", "Currency", "Left records",
                                   "Right records", "Left total", "Right total"],
           [[m.match_id, m.layer, m.rule, m.kind, m.status, m.currency, " ".join(m.left_ids), " ".join(m.right_ids),
             _amount(m.left_total, m.currency, t), _amount(m.right_total, m.currency, t)] for m in r.matches],
           [11, 12, 6, 12, 22, 9, 30, 30, 16, 16], [8, 9], 5, t)
    cols = ["event_id", "source", "event_type", "currency", "gross", "fee", "net", "transaction_ref", "order_ref",
            "batch_ref", "payout_ref", "transaction_date", "file", "row", "outcome_id", "outcome"]

    def ev_rows(rows):
        res = []
        for e in rows:
            vals = []
            for c in cols:
                v = e[c]
                if c in ("gross", "fee", "net") and v is not None:
                    v = Decimal(v)
                elif c == "transaction_date" and v is not None:
                    v = v.isoformat()
                vals.append(v)
            res.append(vals)
        return res
    _sheet(wb, "Unmatched Records", cols, ev_rows([e for e in events if not e["outcome"].startswith("matched (confirmed")]),
           [13, 9, 16, 9, 14, 12, 14, 18, 16, 14, 14, 12, 22, 6, 12, 30], [4, 5, 6], 3, t)
    _sheet(wb, "Exceptions", ["Exception", "Category", "Evidence status", "Currency", "Amount", "Records", "Rule",
                              "Explanation", "Calculation", "Review action", "Evidence needed"],
           [[x.exception_id, CATEGORY_LABELS.get(x.category, x.category), x.status, x.currency,
             _amount(x.amount_minor, x.currency, t), " ".join(x.record_ids), x.rule, x.explanation, x.calculation,
             x.review_action, " | ".join(x.evidence_needed)] for x in r.exceptions],
           [11, 34, 20, 9, 14, 28, 9, 70, 36, 50, 40], [4], 3, t)
    _sheet(wb, "Evidence Ledger", cols, ev_rows(events), [13, 9, 16, 9, 14, 12, 14, 18, 16, 14, 14, 12, 22, 6, 12, 30], [4, 5, 6], 3, t)
    _sheet(wb, "Review Queue", ["Rank", "Exception", "Category", "Status", "Currency", "Amount", "Age (days)", "Score",
                                "Why this priority", "Next step", "Evidence needed"],
           [[q["rank"], q["exception_id"], q["category"], q["status"], q["currency"],
             _amount(q["amount_minor"], q["currency"], t), q["age_days"], q["score"], q["why"], q["next_step"],
             " | ".join(q["evidence_needed"])] for q in out.queue],
           [6, 11, 26, 20, 9, 14, 10, 7, 60, 50, 40], [5], 4, t)
    issues = [i for l in out.loaded.values() for i in l.issues]
    _sheet(wb, "Data Quality", ["Severity", "Code", "Source", "Row", "Field", "Record", "Message"],
           [[i.severity, i.code, i.source, i.row, i.field, i.event_id, i.message] for i in issues],
           [9, 22, 10, 6, 16, 13, 90])
    if out.scenario:
        srows = [["HYPOTHETICAL", out.scenario["name"], out.scenario["description"], None, None, None]]
        for cur, c in out.scenario["comparison"].items():
            for d in c["line_changes"]:
                srows.append([cur, CATEGORY_LABELS.get(d["category"], d["category"]), d["status"],
                              _amount(d["baseline_minor"], cur, t), _amount(d["scenario_minor"], cur, t),
                              _amount(d["change_minor"], cur, t)])
    else:
        srows = [["", "No scenario in this run. Use `settletrail scenario` to evaluate hypotheses; "
                  "results are written separately and never change the baseline.", "", None, None, None]]
    _sheet(wb, "Investigation Scenarios", ["Currency", "Line", "Status", "Baseline", "Scenario", "Change"], srows,
           [12, 60, 22, 16, 16, 16])
    man = out.manifest["reproducible"]
    info = [["Engine version", man["engine_version"]], ["Methodology version", man["methodology_version"]],
            ["Rule set version", man["ruleset_version"]], ["As of", man["as_of"]],
            ["Configuration fingerprint (SHA-256)", man["config_fingerprint"]],
            ["Content fingerprint (SHA-256)", man["content_fingerprint"]], ["Result valid", "YES" if man["valid"] else "NO"]]
    for s, i in man["inputs"].items():
        info.append([f"Input: {s}", f"{i['file']}  sha256={i['sha256']}  rows={i['rows_read']}  excluded={i['excluded_rows']}"])
    for inv in man["invariants"]:
        info.append([f"Invariant: {inv['invariant']}", ("PASS - " if inv["passed"] else "FAIL - ") + inv["detail"]])
    for k, v in man["rules"].items():
        info.append([f"Rule {k}", v])
    info.append(["Generated (UTC, not part of reproducible content)", out.manifest["volatile"]["generated_at_utc"]])
    _sheet(wb, "Run Information", ["Item", "Value"], info, [44, 110], freeze=False)
    wb.save(path)
