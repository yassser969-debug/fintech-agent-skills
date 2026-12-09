"""Output writers: JSON, CSV, Excel workpaper and a self-contained HTML report."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

from .. import money
from ..analysis import CATEGORY_LABELS
from ..model import Source

_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")
_NUMERIC = re.compile(r"^[+-]?\d+(\.\d+)?$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
OUTPUT_NAMES = ("summary.json", "bridge.csv", "exceptions.json", "exceptions.csv", "matches.csv", "events.csv",
                "unmatched_records.csv", "review_queue.csv", "evidence_gaps.json", "data_quality.json",
                "data_quality.csv", "evidence_graph.json", "workpaper.xlsx", "report.html", "manifest.json",
                "clarification.json")


def clear_outputs(out_dir: Path) -> None:
    """Remove SettleTrail output files left by an earlier run, so a folder never mixes two runs."""
    for name in OUTPUT_NAMES:
        f = Path(out_dir) / name
        if f.is_file():
            f.unlink()


def safe_text(value):
    """Neutralise spreadsheet formula injection in untrusted text (OWASP CSV-injection guidance)."""
    if isinstance(value, str):
        value = _CONTROL.sub("\ufffd", value)
        if value.startswith(_DANGEROUS) and not _NUMERIC.match(value):
            return "'" + value
    return value


def dec(minor: int | None, currency: str, table: money.CurrencyTable) -> str | None:
    if minor is None:
        return None
    return str(money.minor_to_decimal(minor, currency, table))


def _write_csv(path: Path, header: list[str], rows: list[list]):
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for r in rows:
            w.writerow([safe_text(v) if v is not None else "" for v in r])


def _json(path: Path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False, default=str) + "\n", encoding="utf-8")


def event_rows(out) -> list[dict]:
    t = out.table
    rows = []
    owner = {}
    for m in out.result.matches:
        for i in m.left_ids + m.right_ids:
            owner[i] = (m.match_id, f"matched ({m.status})")
    for x in out.result.exceptions:
        for i in x.record_ids:
            owner.setdefault(i, (x.exception_id, x.category))
    for eid in sorted(out.result.events):
        e = out.result.events[eid]
        o = owner.get(eid, ("", "carried in fee/batch lines"))
        rows.append({
            "event_id": eid, "source": e.source.value, "event_type": e.event_type, "currency": e.currency,
            "gross": dec(e.gross_minor, e.currency, t), "fee": dec(e.fee_minor, e.currency, t),
            "net": dec(e.net_minor, e.currency, t), "transaction_ref": e.transaction_ref, "order_ref": e.order_ref,
            "original_ref": e.original_ref, "batch_ref": e.batch_ref, "payout_ref": e.payout_ref,
            "transaction_date": e.transaction_date, "settlement_date": e.settlement_date, "value_date": e.value_date,
            "description": e.description, "file": e.provenance.file, "sheet": e.provenance.sheet, "row": e.provenance.row,
            "derived_fields": ",".join(e.derived_fields), "outcome_id": o[0], "outcome": o[1],
        })
    return rows


def summary(out) -> dict:
    t = out.table
    r = out.result
    per_currency = {}
    for cur, tot in r.totals.items():
        br = out.bridge[cur]
        m = out.metrics[cur]
        f = lambda k: dec(tot.get(k, 0), cur, t)
        per_currency[cur] = {
            "input_internal_total": f("internal"),
            "internal_sales": f("internal_sale"), "internal_refunds": f("internal_refund"),
            "provider_gross_sales": f("provider_gross_sale"), "provider_refunds": f("provider_gross_refund"),
            "provider_chargebacks": f("provider_gross_chargeback"),
            "provider_chargeback_reversals": f("provider_gross_chargeback_reversal"),
            "provider_processing_fees": f("provider_fees"),
            "provider_adjustments": f("provider_gross_adjustment"),
            "reserve_held": f("provider_gross_reserve_hold"), "reserve_released": f("provider_gross_reserve_release"),
            "provider_net_movements": f("provider_net"),
            "payouts_reported": dec(-tot.get("provider_payout", 0), cur, t),
            "bank_total": f("bank"),
            "signed_net_difference": dec(br["signed_net_difference_minor"], cur, t),
            "confirmed_explained": dec(br["confirmed_explained_minor"], cur, t),
            "not_confirmed": dec(br["not_confirmed_minor"], cur, t),
            "unresolved_gross_exposure": dec(m["unresolved_gross_exposure_minor"], cur, t),
            "metrics": m,
            "bridge_identity_holds": br["identity_holds"],
        }
    issues = [i for l in out.loaded.values() for i in l.issues]
    return {
        "schema": "settletrail.summary/1",
        "label": out.scenario["label"] if out.scenario else "BASELINE",
        "valid": r.valid,
        "as_of": r.as_of.isoformat(),
        "inputs": {s.value: {"file": l.file, "rows_read": l.rows_read, "events": len(l.events),
                             "excluded_rows": len(l.excluded_rows)} for s, l in out.loaded.items()},
        "out_of_scope_bank_lines": len(r.out_of_scope),
        "per_currency": per_currency,
        "exceptions_by_status": {s: sum(1 for x in r.exceptions if x.status == s)
                                 for s in ("confirmed", "supported_unconfirmed", "ambiguous", "insufficient_evidence", "unexplained")},
        "open_review_items": len(out.queue),
        "data_quality": {sev: sum(1 for i in issues if i.severity == sev) for sev in ("error", "warning", "info")},
        "balance_checks": out.balance_checks,
        "invariants": r.invariants,
        "scenario": out.scenario,
    }


def write_all(out, out_dir: Path, *, xlsx: bool = True, html: bool = True) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t = out.table
    r = out.result
    written = []

    def p(name):
        path = out_dir / name
        written.append(path)
        return path

    summ = summary(out)
    _json(p("summary.json"), summ)
    bridge_rows = []
    for cur, br in out.bridge.items():
        bridge_rows.append([cur, "start", "Internal records total", "", dec(br["internal_total_minor"], cur, t), "", "", 0, ""])
        for l in br["lines"]:
            bridge_rows.append([cur, l["category"], l["label"], l["status"], dec(l["amount_minor"], cur, t),
                                dec(l["positive_minor"], cur, t), dec(l["negative_minor"], cur, t), l["items"],
                                " ".join(l["exception_ids"][:50])])
        bridge_rows.append([cur, "end", "Bank total", "", dec(br["bank_total_minor"], cur, t), "", "", 0, ""])
    _write_csv(p("bridge.csv"), ["currency", "category", "label", "evidence_status", "amount", "positive_items",
                                 "negative_items", "items", "exception_ids"], bridge_rows)
    exc_json = []
    exc_rows = []
    for x in r.exceptions:
        d = {**vars(x), "amount": dec(x.amount_minor, x.currency, t), "label": CATEGORY_LABELS.get(x.category, x.category),
             "sources": [r.events[i].provenance.ref() for i in x.record_ids if i in r.events]}
        exc_json.append(d)
        exc_rows.append([x.exception_id, x.category, x.status, x.currency, d["amount"], " ".join(x.record_ids),
                         x.rule, x.explanation, x.calculation, x.review_action, " | ".join(x.evidence_needed),
                         "yes" if x.requires_action else "no", " | ".join(d["sources"][:20])])
    _json(p("exceptions.json"), {"schema": "settletrail.exceptions/1", "exceptions": exc_json})
    _write_csv(p("exceptions.csv"), ["exception_id", "category", "evidence_status", "currency", "amount", "record_ids",
                                     "rule", "explanation", "calculation", "review_action", "evidence_needed",
                                     "requires_action", "source_rows"], exc_rows)
    _write_csv(p("matches.csv"), ["match_id", "layer", "rule", "kind", "status", "currency", "left_ids", "right_ids",
                                  "left_total", "right_total"],
               [[m.match_id, m.layer, m.rule, m.kind, m.status, m.currency, " ".join(m.left_ids), " ".join(m.right_ids),
                 dec(m.left_total, m.currency, t), dec(m.right_total, m.currency, t)] for m in r.matches])
    ev = event_rows(out)
    cols = list(ev[0]) if ev else ["event_id"]
    _write_csv(p("events.csv"), cols, [[row[c] for c in cols] for row in ev])
    unmatched = [row for row in ev if not row["outcome"].startswith("matched (confirmed")]
    _write_csv(p("unmatched_records.csv"), cols, [[row[c] for c in cols] for row in unmatched])
    _write_csv(p("review_queue.csv"), ["rank", "exception_id", "category", "status", "currency", "amount", "age_days",
                                       "score", "why", "next_step", "evidence_needed"],
               [[q["rank"], q["exception_id"], q["category"], q["status"], q["currency"],
                 dec(q["amount_minor"], q["currency"], t), q["age_days"], q["score"], q["why"], q["next_step"],
                 " | ".join(q["evidence_needed"])] for q in out.queue])
    _json(p("evidence_gaps.json"), {"schema": "settletrail.evidence_gaps/1", "gaps": out.gaps})
    issues = [i.as_dict() for l in out.loaded.values() for i in l.issues]
    _json(p("data_quality.json"), {"schema": "settletrail.data_quality/1", "issues": issues,
                                   "excluded_rows": {s.value: l.excluded_rows for s, l in out.loaded.items()},
                                   "resolved_settings": {s.value: l.resolved_settings for s, l in out.loaded.items()},
                                   "out_of_scope_bank_lines": r.out_of_scope})
    _write_csv(p("data_quality.csv"), ["severity", "code", "source", "row", "field", "event_id", "message"],
               [[i[k] for k in ("severity", "code", "source", "row", "field", "event_id", "message")] for i in issues])
    _json(p("evidence_graph.json"), out.graph)
    if xlsx:
        from .xlsx import write_workpaper
        write_workpaper(out, p("workpaper.xlsx"), summ, ev)
    if html:
        from .html import write_html
        write_html(out, p("report.html"), summ)
    manifest = dict(out.manifest)
    manifest["outputs"] = {w.name: hashlib.sha256(w.read_bytes()).hexdigest() for w in written
                           if w.name not in ("workpaper.xlsx", "report.html")}
    manifest["outputs_note"] = ("Hashes cover deterministic outputs. workpaper.xlsx and report.html embed "
                                "run metadata and are excluded.")
    _json(p("manifest.json"), manifest)
    return written
