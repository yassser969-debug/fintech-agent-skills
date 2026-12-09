"""Bridge aggregation, metrics, evidence gaps, review queue and evidence graph."""

from __future__ import annotations

from collections import defaultdict

from .engine import AMBIGUOUS, CONFIRMED, INSUFFICIENT, STATUSES, SUPPORTED, UNEXPLAINED, Result
from .model import Source

# Bridge line order and labels (internal records -> provider -> payouts -> bank).
CATEGORY_LABELS = {
    "duplicate_record": "Duplicate records excluded",
    "possible_duplicate": "Probable double bookings excluded (different record IDs)",
    "conflicting_records": "Conflicting records (same reference, different values)",
    "settlement_timing": "Internal sales not yet settled (timing)",
    "missing_provider_record": "Internal records with no provider record",
    "amount_mismatch": "Amount differences on reference-linked records",
    "partial_settlement": "Partially settled transactions",
    "rounding_difference": "Rounding differences",
    "currency_mismatch": "Currency mismatches (not converted)",
    "candidate_match": "Matched on amount and date only (review)",
    "group_match": "Matched as a group on one reference (review)",
    "reference_conflict": "Order reference matches but transaction references differ",
    "ambiguous_match": "Ambiguous records (several candidates)",
    "missing_internal_record": "Provider sales with no internal record",
    "refund_missing_internal": "Provider refunds missing from internal records",
    "chargeback": "Chargebacks",
    "chargeback_reversal": "Chargeback reversals",
    "refund_reversal": "Refund reversals",
    "fees_as_recorded": "Processing fees as recorded internally",
    "fee_difference": "Fees above / below internally recorded fees",
    "provider_fees": "Processing fees deducted by the provider",
    "standalone_fee": "Standalone provider fees",
    "reserve_movement": "Reserve holds and releases",
    "unexpected_adjustment": "Provider adjustments",
    "unbatched_provider_events": "Provider events without batch or payout reference",
    "settled_not_paid_out": "Settled, not yet paid out",
    "partial_payout": "Partial payouts of a settlement group",
    "batch_payout_difference": "Payout differs from settlement group net",
    "payout_without_settlement_detail": "Payouts without settlement detail",
    "failed_payout": "Failed payouts (funds returned to provider balance)",
    "payout_failure_difference": "Payout failures that do not agree with the payout",
    "payout_in_transit": "Payouts in transit",
    "payout_not_received": "Payouts not found in the bank statement",
    "partial_payout_receipt": "Payouts partly received",
    "payout_bank_difference": "Differences between payout and bank receipt",
    "unmatched_bank_line": "Bank lines with no provider payout",
}
CATEGORY_ORDER = list(CATEGORY_LABELS)
STATUS_POINTS = {UNEXPLAINED: 3, AMBIGUOUS: 2, INSUFFICIENT: 2, SUPPORTED: 1, CONFIRMED: 0}


def build_bridge(result: Result) -> dict[str, dict]:
    """Per-currency bridge: lines keyed by (category, evidence status)."""
    out = {}
    lines: dict[str, dict[tuple, dict]] = defaultdict(dict)
    for c in result.contributions:
        key = (c.category, c.status)
        line = lines[c.currency].setdefault(key, {
            "category": c.category, "label": CATEGORY_LABELS.get(c.category, c.category), "status": c.status,
            "amount_minor": 0, "positive_minor": 0, "negative_minor": 0, "items": 0,
            "exception_ids": [], "event_ids": [],
        })
        line["amount_minor"] += c.amount
        if c.amount > 0:
            line["positive_minor"] += c.amount
        else:
            line["negative_minor"] += c.amount
        line["items"] += 1
        if c.exception_id:
            line["exception_ids"].append(c.exception_id)
        line["event_ids"].extend(c.event_ids)
    for cur, t in result.totals.items():
        ordered = sorted(lines.get(cur, {}).values(),
                         key=lambda l: (CATEGORY_ORDER.index(l["category"]) if l["category"] in CATEGORY_ORDER else 999,
                                        STATUSES.index(l["status"])))
        for l in ordered:
            l["exception_ids"] = sorted(set(l["exception_ids"]))
            l["event_ids"] = sorted(set(l["event_ids"]))
        confirmed = sum(l["amount_minor"] for l in ordered if l["status"] == CONFIRMED)
        by_status = {s: sum(l["amount_minor"] for l in ordered if l["status"] == s) for s in STATUSES}
        out[cur] = {
            "currency": cur,
            "internal_total_minor": t.get("internal", 0),
            "bank_total_minor": t.get("bank", 0),
            "signed_net_difference_minor": t.get("bank", 0) - t.get("internal", 0),
            "lines": ordered,
            "explained_by_status_minor": by_status,
            "confirmed_explained_minor": confirmed,
            "not_confirmed_minor": t.get("bank", 0) - t.get("internal", 0) - confirmed,
            "identity_holds": t.get("internal", 0) + sum(l["amount_minor"] for l in ordered) == t.get("bank", 0),
        }
    return out


def _ratio(num, den):
    return None if not den else round(num / den, 6)


def metrics(result: Result, bridge: dict) -> dict[str, dict]:
    """Coverage and exposure metrics per currency. Formulas are documented in docs/financial-methodology.md."""
    res = {}
    for cur in result.totals:
        internal = [e for e in result.events.values() if e.source is Source.INTERNAL and e.currency == cur]
        confirmed_ids = set()
        supported_ids = set()
        for m in result.matches:
            if m.layer == "transaction" and m.currency == cur:
                (confirmed_ids if m.status == CONFIRMED else supported_ids).update(m.left_ids)
        abs_total = sum(abs(e.gross_minor) for e in internal)
        abs_conf = sum(abs(e.gross_minor) for e in internal if e.event_id in confirmed_ids)
        abs_supp = sum(abs(e.gross_minor) for e in internal if e.event_id in supported_ids)
        lines = bridge[cur]["lines"]
        gross_all = sum(abs(c.amount) for c in result.contributions if c.currency == cur)
        gross_conf = sum(abs(c.amount) for c in result.contributions if c.currency == cur and c.status == CONFIRMED)
        unresolved = [x for x in result.exceptions if x.currency == cur and x.status != CONFIRMED]
        res[cur] = {
            "internal_records": len(internal),
            "internal_records_confirmed_matched": len(confirmed_ids),
            "internal_records_supported_matched": len(supported_ids),
            "transaction_count_coverage": _ratio(len(confirmed_ids), len(internal)),
            "monetary_coverage_confirmed": _ratio(abs_conf, abs_total),
            "monetary_coverage_including_supported": _ratio(abs_conf + abs_supp, abs_total),
            "explained_discrepancy_coverage": _ratio(gross_conf, gross_all),
            "gross_bridge_movements_minor": gross_all,
            "unresolved_gross_exposure_minor": sum(abs(x.amount_minor) for x in unresolved),
            "signed_net_difference_minor": bridge[cur]["signed_net_difference_minor"],
            "open_review_items": len([x for x in result.exceptions if x.currency == cur and x.requires_action]),
            "bridge_lines": len(lines),
        }
    return res


def review_queue(result: Result) -> list[dict]:
    """Prioritise exceptions with a transparent, documented score.

    score = weight_impact * impact_points + weight_status * status_points + weight_age * age_points
      impact_points: |amount| / materiality >= 1 -> 3, >= 0.5 -> 2, >= 0.1 -> 1, else 0
      status_points: unexplained 3, ambiguous 2, insufficient_evidence 2, supported_unconfirmed 1, confirmed 0
      age_points:    age >= 4x threshold -> 3, >= 2x -> 2, >= 1x -> 1, else 0 (age = as_of - oldest record date)
    """
    rc = result.config.review
    queue = []
    for x in result.exceptions:
        if not x.requires_action:
            continue
        mat = rc.materiality_by_currency.get(x.currency, rc.materiality_minor) or 1
        size = abs(x.amount_minor)
        if x.amount_minor == 0:
            size = max((abs(result.events[i].gross_minor) for i in x.record_ids if i in result.events), default=0)
        r = size / mat
        impact = 3 if r >= 1 else 2 if r >= 0.5 else 1 if r >= 0.1 else 0
        status_pts = STATUS_POINTS[x.status]
        dates = [result.events[i].date for i in x.record_ids if i in result.events and result.events[i].date]
        age = (result.as_of - min(dates)).days if dates else 0
        th = max(rc.age_threshold_days, 1)
        age_pts = 3 if age >= 4 * th else 2 if age >= 2 * th else 1 if age >= th else 0
        score = rc.weight_impact * impact + rc.weight_status * status_pts + rc.weight_age * age_pts
        queue.append({
            "exception_id": x.exception_id, "category": x.category, "status": x.status, "currency": x.currency,
            "amount_minor": x.amount_minor, "age_days": age, "score": score,
            "why": f"impact {impact} (|{size}| vs materiality {mat}) x{rc.weight_impact}; "
                   f"evidence {status_pts} ({x.status}) x{rc.weight_status}; age {age_pts} ({age} days) x{rc.weight_age}",
            "next_step": x.review_action,
            "evidence_needed": x.evidence_needed,
        })
    queue.sort(key=lambda q: (-q["score"], -abs(q["amount_minor"]), q["exception_id"]))
    for rank, q in enumerate(queue, start=1):
        q["rank"] = rank
    return queue


def evidence_gaps(result: Result, fmt) -> list[dict]:
    """Specific investigation questions, with possible (unapplied) explanations of equal amount.

    For each unresolved exception, other documented items of exactly the same absolute amount and
    currency are listed as leads. They are never applied to the bridge automatically.
    """
    by_amount: dict[tuple, list] = defaultdict(list)
    for x in result.exceptions:
        if x.amount_minor and x.status in (CONFIRMED, SUPPORTED):
            by_amount[(x.currency, abs(x.amount_minor))].append(x)
    gaps = []
    for x in result.exceptions:
        if x.status == CONFIRMED or not x.requires_action:
            continue
        leads = [y for y in by_amount.get((x.currency, abs(x.amount_minor)), []) if y.exception_id != x.exception_id]
        question = (f"{CATEGORY_LABELS.get(x.category, x.category)} of {fmt(x.amount_minor, x.currency)} "
                    f"({', '.join(x.record_ids[:4])}{'...' if len(x.record_ids) > 4 else ''}). {x.review_action}")
        if leads:
            question += (" The files also contain " + "; ".join(
                f"{y.exception_id} ({CATEGORY_LABELS.get(y.category, y.category)}, {fmt(y.amount_minor, y.currency)})" for y in leads[:3])
                + " of the same amount; check whether they are related before treating this as unexplained.")
        gaps.append({
            "exception_id": x.exception_id, "status": x.status, "question": question,
            "evidence_needed": x.evidence_needed,
            "possible_related_items": [y.exception_id for y in leads[:5]],
        })
    gaps.sort(key=lambda g: (-abs(next(e.amount_minor for e in result.exceptions if e.exception_id == g["exception_id"])), g["exception_id"]))
    return gaps


def evidence_graph(result: Result, bridge: dict) -> dict:
    """Lightweight node/edge graph from source rows to bridge lines (JSON-serialisable)."""
    nodes, edges = [], []
    for eid in sorted(result.events):
        e = result.events[eid]
        nodes.append({"id": eid, "kind": f"{e.source.value}_event", "event_type": e.event_type,
                      "currency": e.currency, "amount_minor": e.gross_minor,
                      "file": e.provenance.file, "sheet": e.provenance.sheet, "row": e.provenance.row})
    for b in result.batches:
        nodes.append({"id": b.key, "kind": "settlement_group", "currency": b.currency, "net_minor": b.net_minor, "status": b.status})
    for m in result.matches:
        nodes.append({"id": m.match_id, "kind": "match", "rule": m.rule, "status": m.status, "layer": m.layer})
        for i in m.left_ids + m.right_ids:
            edges.append({"from": i, "to": m.match_id, "relation": "matched_in"})
    for x in result.exceptions:
        nodes.append({"id": x.exception_id, "kind": "exception", "category": x.category, "status": x.status,
                      "currency": x.currency, "amount_minor": x.amount_minor, "rule": x.rule})
        for i in x.record_ids:
            edges.append({"from": i, "to": x.exception_id, "relation": "evidence_for"})
    for cur, br in bridge.items():
        for l in br["lines"]:
            lid = f"BRIDGE:{cur}:{l['category']}:{l['status']}"
            nodes.append({"id": lid, "kind": "bridge_line", "currency": cur, "category": l["category"],
                          "status": l["status"], "amount_minor": l["amount_minor"]})
            for x in l["exception_ids"]:
                edges.append({"from": x, "to": lid, "relation": "contributes_to"})
            if not l["exception_ids"]:
                for i in l["event_ids"]:
                    edges.append({"from": i, "to": lid, "relation": "contributes_to"})
    for a, b, rel in result.links:
        edges.append({"from": a, "to": b, "relation": rel})
    edges = sorted({(e["from"], e["to"], e["relation"]) for e in edges})
    return {"schema": "settletrail.evidence_graph/1", "nodes": nodes,
            "edges": [{"from": a, "to": b, "relation": r} for a, b, r in edges]}


def trace(graph: dict, node_id: str) -> list[str]:
    """All source events reachable backwards from a node (e.g. a bridge line)."""
    back: dict[str, list[str]] = defaultdict(list)
    for e in graph["edges"]:
        back[e["to"]].append(e["from"])
    kinds = {n["id"]: n["kind"] for n in graph["nodes"]}
    seen, stack, sources = set(), [node_id], []
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        if kinds.get(n, "").endswith("_event") and n != node_id:
            sources.append(n)
        stack.extend(back.get(n, []))
    return sorted(set(sources))
