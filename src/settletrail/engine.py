"""Deterministic three-way settlement reconciliation and exception investigation.

Layers:
    internal records  --(transaction layer)-->  provider events
    provider events   --(batch layer)-------->  provider payouts
    provider payouts  --(payout layer)------->  bank lines

Every valid event ends up in exactly one classification, and every classification
contributes a signed amount to the reconciliation bridge. The bridge identity

    internal total + sum(bridge contributions) == bank total      (per currency)

is then checked against independently summed totals. See docs/financial-methodology.md.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from dataclasses import dataclass, field

from .config import RunConfig
from .model import MATCHABLE_TYPES, PAYOUT_LAYER_TYPES, Event, Issue, Source

RULESET_VERSION = "2026.12-r1"

# Evidence statuses (ordered from strongest to weakest).
CONFIRMED = "confirmed"
SUPPORTED = "supported_unconfirmed"
AMBIGUOUS = "ambiguous"
INSUFFICIENT = "insufficient_evidence"
UNEXPLAINED = "unexplained"
STATUSES = (CONFIRMED, SUPPORTED, AMBIGUOUS, INSUFFICIENT, UNEXPLAINED)

RULES = {
    "R1": "Exact transaction reference, same event type and currency, unique on both sides",
    "R2": "Exact settlement batch reference (provider events to payout)",
    "R3": "Exact payout reference found in bank line text",
    "R4": "Exact order reference, same event type and currency",
    "R5": "Equal amount, same currency and type, dates within the window, mutually unique candidate",
    "R6": "Explicit one-to-many on a shared reference with equal totals",
    "R7": "Explicit many-to-one on a shared reference with equal totals",
    "R8": "Partial settlement: linked by reference, provider total below internal total",
    "R9": "Refund, chargeback and reversal linkage through original reference",
    "R10": "Candidate set requiring human review (no automatic decision)",
}


@dataclass
class Match:
    match_id: str
    layer: str                  # "transaction" | "payout"
    rule: str
    kind: str                   # one_to_one | one_to_many | many_to_one
    status: str                 # confirmed | supported_unconfirmed
    currency: str
    left_ids: list[str]
    right_ids: list[str]
    left_total: int
    right_total: int

    @property
    def difference(self) -> int:
        return self.right_total - self.left_total


@dataclass
class Contribution:
    currency: str
    category: str
    status: str
    amount: int
    event_ids: list[str]
    exception_id: str | None = None


@dataclass
class ExceptionRecord:
    exception_id: str
    category: str
    status: str
    currency: str
    amount_minor: int           # signed effect on the bridge (internal -> bank)
    record_ids: list[str]
    rule: str
    explanation: str
    calculation: str
    review_action: str
    evidence_needed: list[str]
    dates: dict[str, str] = field(default_factory=dict)
    alternatives: list[dict] = field(default_factory=list)
    requires_action: bool = True
    resolution_status: str = "open"


@dataclass
class Batch:
    key: str
    currency: str
    event_ids: list[str]
    net_minor: int
    payout_ids: list[str] = field(default_factory=list)
    status: str = ""


@dataclass
class Result:
    config: RunConfig
    as_of: dt.date
    events: dict[str, Event]
    matches: list[Match]
    exceptions: list[ExceptionRecord]
    contributions: list[Contribution]
    batches: list[Batch]
    links: list[tuple[str, str, str]]           # (from_id, to_id, relation)
    totals: dict[str, dict[str, int]]           # currency -> {"internal": x, "bank": y, ...}
    invariants: list[dict]
    issues: list[Issue]
    out_of_scope: list[str]

    @property
    def valid(self) -> bool:
        return all(i["passed"] for i in self.invariants)


class InvariantViolation(RuntimeError):
    pass


MIN_PAYOUT_REF_LEN = 3


def _refs_conflict(a: Event, b: Event) -> bool:
    """True if both records carry a transaction or order reference and the references differ."""
    return any(x and y and x != y for x, y in ((a.transaction_ref, b.transaction_ref), (a.order_ref, b.order_ref)))


def _tokens(text: str | None) -> set[str]:
    """Whole tokens of a bank text. A payout reference must equal a token exactly (no substring match)."""
    return {t.lower() for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9_\-]*", text or "")}


_SINGLE_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*")


def _ref_in_text(ref: str, tokens: set[str], text: str) -> bool:
    """True if a payout reference occurs in a bank text as a whole token or whole phrase.

    References made of one token (PO-123) must equal a token of the text. References containing
    other characters (PO/2026/7, "PO 77") must occur with no letter, digit, '_' or '-' directly
    before or after them.
    """
    r = ref.lower()
    if _SINGLE_TOKEN.fullmatch(ref):
        return r in tokens
    return re.search(r"(?<![a-z0-9_\-])" + re.escape(r) + r"(?![a-z0-9_\-])", text) is not None


class Reconciler:
    def __init__(self, internal: list[Event], provider: list[Event], bank: list[Event], cfg: RunConfig,
                 issues: list[Issue] | None = None):
        self.cfg = cfg
        self.issues = list(issues or [])
        self.out_of_scope: list[str] = []
        if cfg.bank_include_patterns:
            pats = [p.lower() for p in cfg.bank_include_patterns]
            kept = []
            for e in bank:
                text = f"{e.description or ''} {e.source_record_id or ''}".lower()
                if any(p in text for p in pats):
                    kept.append(e)
                else:
                    self.out_of_scope.append(e.event_id)
            bank = kept
        # Deterministic ordering everywhere: by event_id.
        self.internal = sorted(internal, key=lambda e: e.event_id)
        self.provider = sorted(provider, key=lambda e: e.event_id)
        self.bank = sorted(bank, key=lambda e: e.event_id)
        self.events = {e.event_id: e for e in self.internal + self.provider + self.bank}
        dates = [e.date for e in self.events.values() if e.date]
        self.as_of = cfg.as_of or (max(dates) if dates else dt.date.today())
        self.matches: list[Match] = []
        self.exceptions: list[ExceptionRecord] = []
        self.contributions: list[Contribution] = []
        self.links: list[tuple[str, str, str]] = []
        self.batches: list[Batch] = []
        self.consumed: dict[str, str] = {}          # event_id -> match/exception id that owns it
        self.payout_expected: dict[str, int] = {}   # payout id -> amount still expected in the bank (partial failures)
        self.conflicted_payouts: set[str] = set()
        self._counters = defaultdict(int)

    # -- helpers ---------------------------------------------------------------
    def _next(self, prefix: str) -> str:
        self._counters[prefix] += 1
        return f"{prefix}-{self._counters[prefix]:05d}"

    def _consume(self, ids, owner):
        for i in ids:
            if i in self.consumed:
                raise InvariantViolation(f"Event {i} consumed by both {self.consumed[i]} and {owner}")
            self.consumed[i] = owner

    def _expected(self, p: Event) -> int:
        """Amount of a payout expected to arrive in the bank (positive)."""
        return self.payout_expected.get(p.event_id, -p.gross_minor)

    def _fmt(self, e: Event) -> str:
        ref = e.transaction_ref or e.order_ref or e.payout_ref or e.source_record_id or "no reference"
        return f"{e.event_id} ({e.provenance.ref()}, {e.event_type} {ref}, {e.gross_minor} {e.currency} minor)"

    def _exception(self, category, status, currency, amount, record_ids, rule, explanation, calculation,
                   review_action, evidence_needed, *, alternatives=None, requires_action=True, contribute=True,
                   consume=True) -> ExceptionRecord:
        exc_id = self._next("EXC")
        recs = sorted(set(record_ids))
        dates = {}
        for rid in recs:
            ev = self.events.get(rid)
            if ev and ev.date:
                dates[rid] = ev.date.isoformat()
        exc = ExceptionRecord(exc_id, category, status, currency, amount, recs, rule, explanation, calculation,
                              review_action, list(evidence_needed), dates, alternatives or [], requires_action)
        self.exceptions.append(exc)
        if consume:
            self._consume(recs, exc_id)
        if contribute:
            self.contributions.append(Contribution(currency, category, status, amount, recs, exc_id))
        return exc

    def _match(self, layer, rule, kind, status, currency, left, right) -> Match:
        if layer == "transaction":
            lt = sum(self.events[i].gross_minor for i in left)
            rt = sum(self.events[i].gross_minor for i in right)
        else:
            lt = sum(self._expected(self.events[i]) for i in left)  # payout amounts are negative balance movements
            rt = sum(self.events[i].gross_minor for i in right)
        m = Match(self._next("MAT"), layer, rule, kind, status, currency, sorted(left), sorted(right), lt, rt)
        self.matches.append(m)
        self._consume(left + right, m.match_id)
        for a in left:
            for b in right:
                self.links.append((a, b, f"matched:{rule}"))
        return m

    # -- step 0: duplicates and conflicts ----------------------------------------
    def _duplicates(self, events: list[Event], source: Source):
        groups: dict[tuple, list[Event]] = defaultdict(list)
        for e in events:
            if source is Source.BANK:
                if e.source_record_id:
                    groups[("rid", e.source_record_id)].append(e)
                continue
            if e.source_record_id:
                groups[("rid", e.source_record_id)].append(e)
            elif e.event_type in MATCHABLE_TYPES and e.transaction_ref:
                groups[("txn", e.event_type, e.transaction_ref)].append(e)
            elif e.event_type in MATCHABLE_TYPES and e.order_ref and source is Source.INTERNAL:
                groups[("ord", e.event_type, e.order_ref)].append(e)
        dropped: set[str] = set()     # exact copies: removed from all later steps
        no_match: set[str] = set()    # conflicting records: kept (money may have moved) but never matched
        for key, grp in sorted(groups.items(), key=lambda kv: kv[1][0].event_id):
            if len(grp) < 2:
                continue
            first = grp[0]
            same = all((g.gross_minor, g.currency, g.fee_minor, g.date, g.event_type) ==
                       (first.gross_minor, first.currency, first.fee_minor, first.date, first.event_type) for g in grp)
            label = {"rid": "record ID", "txn": "transaction reference", "ord": "order reference"}[key[0]]
            if key[0] == "ord":
                # Several lines per order are normal (split shipments, partial captures). They are left to
                # reference matching, which only confirms them when totals agree (R6/R7).
                continue
            if same:
                for dup in grp[1:]:
                    # Provider copies are dropped from every later step, so they never enter the bridge.
                    amount = 0 if source is Source.PROVIDER else self._bridge_amount_excluded(dup)
                    self._exception(
                        "duplicate_record", CONFIRMED, dup.currency, amount, [dup.event_id], "DQ-DUP",
                        f"{self._fmt(dup)} repeats {first.event_id} with the same {label}, amount, currency and date. "
                        "The copy is excluded from matching.",
                        f"Excluded copy contributes {amount} to the bridge (removing it from the {source.value} side).",
                        f"Confirm in the {source.value} system that {first.event_id} and {dup.event_id} are one record and correct the export or ledger.",
                        [f"{source.value} system record for {label} {key[-1]}"],
                    )
                    self.links.append((dup.event_id, first.event_id, "duplicate_of"))
                    dropped.add(dup.event_id)
            else:
                for g in grp:
                    # Payout-layer rows have no bridge effect of their own; their group is reported by the batch layer.
                    amount = 0 if g.event_type in PAYOUT_LAYER_TYPES else self._bridge_amount_excluded(g)
                    self._exception(
                        "conflicting_records", AMBIGUOUS, g.currency, amount, [g.event_id], "DQ-CONFLICT",
                        f"{self._fmt(g)} shares {label} {key[-1]} with "
                        f"{', '.join(x.event_id for x in grp if x is not g)} but the amounts, dates or types differ. "
                        "None of these records is matched until the conflict is resolved.",
                        f"Record excluded from matching; contributes {amount} to the bridge.",
                        f"Determine which {source.value} record for {label} {key[-1]} is authoritative.",
                        [f"Authoritative {source.value} record for {label} {key[-1]}"],
                    )
                    no_match.add(g.event_id)
        if source is Source.INTERNAL:
            # Rows with different record IDs but the same type, transaction reference, amount, currency, fee
            # and date are probably one sale booked twice. Distinct IDs make this supported, not confirmed.
            tgroups: dict[tuple, list[Event]] = defaultdict(list)
            for e in events:
                if (e.source_record_id and e.event_type in MATCHABLE_TYPES and e.transaction_ref
                        and e.event_id not in dropped and e.event_id not in no_match):
                    tgroups[(e.event_type, e.transaction_ref, e.gross_minor, e.currency, e.fee_minor, e.date)].append(e)
            for key, grp in sorted(tgroups.items(), key=lambda kv: kv[1][0].event_id):
                if len(grp) < 2:
                    continue
                first = grp[0]
                for dup in grp[1:]:
                    amount = self._bridge_amount_excluded(dup)
                    self._exception(
                        "possible_duplicate", SUPPORTED, dup.currency, amount, [dup.event_id], "DQ-DUP",
                        f"{self._fmt(dup)} has a different record ID from {first.event_id} but the same transaction "
                        f"reference {key[1]}, type, amount, currency, fee and date. It is treated as a probable double "
                        "booking and excluded from matching.",
                        f"Excluded record contributes {amount} to the bridge.",
                        f"Confirm whether {first.event_id} and {dup.event_id} are one sale booked twice; if they are two "
                        "genuine sales, the provider should show two transactions.",
                        [f"Internal ledger detail for both records with transaction reference {key[1]}"],
                    )
                    self.links.append((dup.event_id, first.event_id, "possible_duplicate_of"))
                    dropped.add(dup.event_id)
        kept = [e for e in events if e.event_id not in dropped]
        return kept, no_match

    def _bridge_amount_excluded(self, e: Event) -> int:
        """Effect on the bridge of an event that is excluded from matching."""
        if e.source is Source.INTERNAL:
            return -e.gross_minor
        if e.source is Source.PROVIDER:
            return e.gross_minor  # its fee is accounted in the fee lines
        return e.gross_minor

    # -- step 1: transaction layer ---------------------------------------------
    def _transaction_layer(self, internal: list[Event], provider: list[Event]):
        tol = self.cfg.rounding_tolerance_minor
        p_txn = [e for e in provider if e.event_type in MATCHABLE_TYPES]
        open_i = {e.event_id: e for e in internal if e.event_type in MATCHABLE_TYPES}
        open_p = {e.event_id: e for e in p_txn}

        def diff_exception(i_ids, p_ids, currency, rule, kind):
            it = sum(self.events[i].gross_minor for i in i_ids)
            pt = sum(self.events[p].gross_minor for p in p_ids)
            d = pt - it
            ev = self.events[i_ids[0]]
            ref = ev.transaction_ref or ev.order_ref
            for x in i_ids:
                open_i.pop(x, None)
            for x in p_ids:
                open_p.pop(x, None)
            for a in i_ids:
                for b in p_ids:
                    self.links.append((a, b, f"linked:{rule}"))
            calc = f"provider {pt} - internal {it} = {d} (minor units)"
            if tol and abs(d) <= tol:
                return self._exception("rounding_difference", SUPPORTED, currency, d, i_ids + p_ids, rule,
                                       f"Records linked by reference {ref} differ by {d} minor units, within the rounding tolerance of {tol}.",
                                       calc, "Confirm the rounding policy of both systems.",
                                       ["Rounding policy of the provider and the internal system"])
            sale_like = ev.event_type == "sale"
            if sale_like and 0 < pt < it:
                return self._exception("partial_settlement", SUPPORTED, currency, d, i_ids + p_ids, "R8",
                                       f"Reference {ref}: the provider has settled {pt} of {it} minor units recorded internally; "
                                       f"{it - pt} minor units are not (yet) settled.",
                                       calc, "Check whether the remaining capture is pending, was cancelled or failed.",
                                       [f"Provider capture history for {ref}", "Next settlement report"])
            return self._exception("amount_mismatch", UNEXPLAINED, currency, d, i_ids + p_ids, rule,
                                   f"Records linked by reference {ref} disagree on the amount ({it} internal vs {pt} provider).",
                                   calc, "Compare the order, capture and any partial refunds in both systems.",
                                   [f"Order and capture detail for {ref} in both systems"])

        # R1 / R4: reference matching
        for ref_field, rule in (("transaction_ref", "R1"), ("order_ref", "R4")):
            ig: dict[tuple, list[str]] = defaultdict(list)
            pg: dict[tuple, list[str]] = defaultdict(list)
            for e in open_i.values():
                r = getattr(e, ref_field)
                if r:
                    ig[(e.event_type, r)].append(e.event_id)
            for e in open_p.values():
                r = getattr(e, ref_field)
                if r:
                    pg[(e.event_type, r)].append(e.event_id)
            for key in sorted(set(ig) & set(pg)):
                i_ids, p_ids = sorted(ig[key]), sorted(pg[key])
                if any(x not in open_i for x in i_ids) or any(x not in open_p for x in p_ids):
                    continue
                currencies = {self.events[x].currency for x in i_ids + p_ids}
                if len(currencies) > 1:
                    for x in i_ids:
                        open_i.pop(x)
                    for x in p_ids:
                        open_p.pop(x)
                    for side_ids, side in ((i_ids, "internal"), (p_ids, "provider")):
                        for x in side_ids:
                            e = self.events[x]
                            self._exception(
                                "currency_mismatch", INSUFFICIENT, e.currency, self._bridge_amount_excluded(e), [x], rule,
                                f"Reference {key[1]} links records in different currencies ({', '.join(sorted(currencies))}). "
                                "SettleTrail does not convert currencies without a documented rate.",
                                f"{side} record kept in its own currency bridge: {self._bridge_amount_excluded(e)} {e.currency} minor.",
                                "Obtain the conversion rate, source and date used by the provider, then reconcile in one currency.",
                                ["FX rate, rate source and conversion date", "Provider conversion fee detail"])
                            self.links.append((x, (p_ids if side == "internal" else i_ids)[0], "same_reference_different_currency"))
                    continue
                cur = currencies.pop()
                it = sum(self.events[x].gross_minor for x in i_ids)
                pt = sum(self.events[x].gross_minor for x in p_ids)
                txn_conflict = rule == "R4" and any(
                    self.events[a].transaction_ref and self.events[b].transaction_ref
                    and self.events[a].transaction_ref != self.events[b].transaction_ref
                    for a in i_ids for b in p_ids)
                if txn_conflict:
                    for x in i_ids:
                        open_i.pop(x)
                    for x in p_ids:
                        open_p.pop(x)
                    if it == pt:
                        m = self._match("transaction", rule, "one_to_one" if len(i_ids) == len(p_ids) == 1 else "group",
                                        SUPPORTED, cur, i_ids, p_ids)
                        note = f"Matched as supported (not confirmed): {m.match_id}; bridge effect 0."
                        amt = 0
                    else:
                        for a in i_ids:
                            for b in p_ids:
                                self.links.append((a, b, "linked:R4"))
                        amt = pt - it
                        note = f"provider {pt} - internal {it} = {amt} (minor units)"
                    self._exception(
                        "reference_conflict", AMBIGUOUS, cur, amt, i_ids + p_ids, "R4",
                        f"Records share order reference {key[1]} but carry different transaction references "
                        f"({', '.join(sorted({self.events[x].transaction_ref or '-' for x in i_ids + p_ids}))}).",
                        note, "Confirm which transaction belongs to this order.",
                        [f"Provider transaction detail for order {key[1]}"],
                        consume=it != pt)
                    continue
                if len(i_ids) == 1 and len(p_ids) == 1:
                    if it == pt:
                        self._match("transaction", rule, "one_to_one", CONFIRMED, cur, i_ids, p_ids)
                        open_i.pop(i_ids[0]); open_p.pop(p_ids[0])
                    else:
                        diff_exception(i_ids, p_ids, cur, rule, "one_to_one")
                elif len(i_ids) == 1 or len(p_ids) == 1:
                    kind = "one_to_many" if len(i_ids) == 1 else "many_to_one"
                    r = "R6" if kind == "one_to_many" else "R7"
                    if it == pt:
                        self._match("transaction", r, kind, CONFIRMED, cur, i_ids, p_ids)
                        for x in i_ids:
                            open_i.pop(x)
                        for x in p_ids:
                            open_p.pop(x)
                    else:
                        diff_exception(i_ids, p_ids, cur, r, kind)
                else:
                    # Many-to-many on one reference: the reference ties the groups together, but not the pairs.
                    if it == pt:
                        m = self._match("transaction", rule, "many_to_many", SUPPORTED, cur, i_ids, p_ids)
                        for x in i_ids:
                            open_i.pop(x)
                        for x in p_ids:
                            open_p.pop(x)
                        self._exception(
                            "group_match", SUPPORTED, cur, 0, i_ids + p_ids, rule,
                            f"{len(i_ids)} internal and {len(p_ids)} provider records share reference {key[1]} and their "
                            f"totals agree ({it} minor units), but the individual records cannot be paired.",
                            f"Matched as a group (supported): {m.match_id}; bridge effect 0.",
                            "Confirm the line-level breakdown if it matters for the books.",
                            [f"Line-level capture detail for {key[1]}"], consume=False)
                    else:
                        diff_exception(i_ids, p_ids, cur, rule, "many_to_many")

        # R5: amount / currency / type / date candidates (bounded by bucket)
        self._candidate_stage(
            list(open_i.values()), list(open_p.values()), layer="transaction",
            key=lambda e: (e.event_type, e.currency, e.gross_minor),
            window=self.cfg.match_window_days,
        )
        open_i = {k: v for k, v in open_i.items() if k not in self.consumed}
        open_p = {k: v for k, v in open_p.items() if k not in self.consumed}

        # Remaining internal records
        lag_start = self.as_of - dt.timedelta(days=self.cfg.settlement_lag_days)
        for e in sorted(open_i.values(), key=lambda x: x.event_id):
            ref = e.transaction_ref or e.order_ref or "(no reference)"
            if e.date and e.date > lag_start:
                self._exception("settlement_timing", SUPPORTED, e.currency, -e.gross_minor, [e.event_id], "TIMING",
                                f"{self._fmt(e)} is dated {e.date}, within {self.cfg.settlement_lag_days} days of the as-of date "
                                f"{self.as_of}; it may not have been settled yet.",
                                f"Internal amount removed from the bridge: {-e.gross_minor}.",
                                f"Check the next settlement report for {ref}.",
                                [f"Settlement report covering dates after {self.as_of}"])
            else:
                self._exception("missing_provider_record", UNEXPLAINED, e.currency, -e.gross_minor, [e.event_id], "UNMATCHED",
                                f"{self._fmt(e)} has no corresponding provider record and is older than the settlement lag.",
                                f"Internal amount removed from the bridge: {-e.gross_minor}.",
                                f"Search the provider dashboard for {ref}; confirm whether the payment failed, was voided or was settled under another reference.",
                                [f"Provider transaction search result for {ref}"])
        # Remaining provider transaction events
        for e in sorted(open_p.values(), key=lambda x: x.event_id):
            ref = e.transaction_ref or e.order_ref or "(no reference)"
            if e.event_type == "refund":
                cat, status = "refund_missing_internal", CONFIRMED
                expl = f"The provider report shows refund {self._fmt(e)} that is not in the internal records."
                action = f"Confirm the refund for {ref} was authorised and record it in the internal ledger."
                need = [f"Refund approval or customer-service record for {ref}"]
            elif e.event_type == "chargeback":
                cat, status = "chargeback", CONFIRMED
                expl = f"The provider debited chargeback {self._fmt(e)}."
                action = f"Review the dispute for {ref}; decide whether to submit evidence before the provider's deadline."
                need = [f"Dispute notification and reason code for {ref}"]
            else:
                cat, status = "missing_internal_record", SUPPORTED
                expl = f"The provider settled {self._fmt(e)} but no internal record matches it."
                action = f"Locate {ref} in the order system; it may be unrecorded, test activity or recorded under another reference."
                need = [f"Order-system record for {ref}"]
            self._exception(cat, status, e.currency, e.gross_minor, [e.event_id], "UNMATCHED", expl,
                            f"Provider gross added to the bridge: {e.gross_minor}.", action, need)

    def _candidate_stage(self, left: list[Event], right: list[Event], *, layer: str, key, window: int,
                         left_amount=None, date_of=None):
        """Mutually unique equal-amount candidates become supported matches; other overlaps are ambiguous."""
        date_of = date_of or (lambda e: e.date)
        cap = self.cfg.max_candidates
        buckets_r: dict[tuple, list[Event]] = defaultdict(list)
        for e in right:
            buckets_r[key(e) if layer == "transaction" else (e.currency, e.gross_minor)].append(e)
        edges: dict[str, list[str]] = defaultdict(list)
        redges: dict[str, list[str]] = defaultdict(list)
        overflow: set[str] = set()
        for e in left:
            k = key(e) if layer == "transaction" else (e.currency, left_amount(e))
            bucket = buckets_r.get(k, [])
            cands = []
            for r in bucket:
                d1, d2 = date_of(e), r.date
                if d1 is None or d2 is None:
                    continue
                if layer == "transaction" and _refs_conflict(e, r):
                    continue
                if layer == "transaction":
                    ok = abs((d2 - d1).days) <= window
                else:
                    ok = -window <= (d2 - d1).days <= self.cfg.payout_lag_days + window
                if ok:
                    cands.append(r.event_id)
                if len(cands) > cap:
                    overflow.add(e.event_id)
                    break
            for c in cands:
                edges[e.event_id].append(c)
                redges[c].append(e.event_id)
        # connected components (union-find)
        parent: dict[str, str] = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for a, bs in edges.items():
            for b in bs:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
        comps: dict[str, list[str]] = defaultdict(list)
        for n in list(parent):
            comps[find(n)].append(n)
        left_ids = {e.event_id for e in left}
        for root in sorted(comps):
            nodes = sorted(comps[root])
            ls = [n for n in nodes if n in left_ids]
            rs = [n for n in nodes if n not in left_ids]
            cur = self.events[nodes[0]].currency
            if len(ls) == 1 and len(rs) == 1 and ls[0] not in overflow:
                m = self._match(layer, "R5", "one_to_one", SUPPORTED, cur, ls, rs)
                a, b = self.events[ls[0]], self.events[rs[0]]
                self._exception(
                    "candidate_match", SUPPORTED, cur, 0, ls + rs, "R5",
                    f"{self._fmt(a)} and {self._fmt(b)} are the only candidates for each other on amount, currency and date, "
                    "but no shared reference confirms the link.",
                    f"Matched as supported (not confirmed): {m.match_id}; bridge effect 0.",
                    "Confirm the link using a reference, customer or remittance detail; reject it if it is coincidental.",
                    ["A shared reference (payout ID, transaction ID or remittance detail) linking the two records"],
                    contribute=True, consume=False)
            else:
                alts = []
                for l in ls:
                    for r in edges.get(l, [])[:cap]:
                        alts.append({"left": l, "right": r, "date_gap_days": (self.events[r].date - date_of(self.events[l])).days})
                for n in nodes:
                    e = self.events[n]
                    # internal records leave the bridge; provider/bank records enter it; a payout's
                    # gross is negative, so an unmatched payout leaves the bank expectation.
                    if e.source is Source.INTERNAL:
                        amt = -e.gross_minor
                    elif e.source is Source.PROVIDER and e.event_type == "payout":
                        amt = -self._expected(e)
                    else:
                        amt = e.gross_minor
                    self._exception(
                        "ambiguous_match", AMBIGUOUS, e.currency, amt, [n], "R10",
                        f"{self._fmt(e)} has several equally plausible counterparts on amount, currency and date "
                        f"({len(ls)} x {len(rs)} candidates). No automatic decision was made.",
                        f"Record left unmatched; bridge effect {amt}.",
                        "Use a reference or other evidence to choose the correct counterpart.",
                        ["Reference linking this record to exactly one counterpart"],
                        alternatives=[a for a in alts if n in (a["left"], a["right"])][:cap])

    # -- step 2: provider fees and non-transaction events -----------------------
    def _fees_and_other(self, provider: list[Event]):
        """Account for every provider fee exactly once.

        * Fees on matched transactions whose internal records carry a recorded fee:
          the recorded part goes to 'fees_as_recorded', any excess/shortfall to a
          'fee_difference' exception.
        * All other fee amounts go to 'provider_fees'.
        Standalone fee rows (event type 'fee') are reported separately below.
        """
        handled: set[str] = set()
        for m in self.matches:
            if m.layer != "transaction":
                continue
            ifees = [self.events[i].fee_minor for i in m.left_ids]
            pfees = [self.events[p].fee_minor for p in m.right_ids]
            if any(f is None for f in ifees) or any(f is None for f in pfees):
                continue
            recorded, charged = sum(ifees), sum(pfees)
            handled |= set(m.right_ids)
            if recorded:
                self.contributions.append(Contribution(m.currency, "fees_as_recorded", m.status, recorded, sorted(m.right_ids)))
            if charged != recorded:
                self._exception(
                    "fee_difference", m.status, m.currency, charged - recorded, m.left_ids + m.right_ids, "FEE",
                    f"The provider charged {charged} minor units in fees on {', '.join(m.right_ids)}, "
                    f"against {recorded} recorded internally.",
                    f"provider fee {charged} - recorded fee {recorded} = {charged - recorded}",
                    "Compare the charge with the fee schedule in the provider agreement.",
                    ["Provider fee schedule / pricing agreement", "Fee breakdown (interchange, scheme, markup)"],
                    consume=False)
        ids_by_cur: dict[str, list[str]] = defaultdict(list)
        amt_by_cur: dict[str, int] = defaultdict(int)
        for e in provider:
            if e.event_type in PAYOUT_LAYER_TYPES or not e.fee_minor or e.event_id in handled:
                continue
            ids_by_cur[e.currency].append(e.event_id)
            amt_by_cur[e.currency] += e.fee_minor
        for cur in sorted(ids_by_cur):
            self.contributions.append(Contribution(cur, "provider_fees", CONFIRMED, amt_by_cur[cur], sorted(ids_by_cur[cur])))
        # Standalone provider events
        for e in provider:
            if e.event_type in MATCHABLE_TYPES or e.event_type in PAYOUT_LAYER_TYPES or e.event_id in self.consumed:
                continue
            t = e.event_type
            g = e.gross_minor
            linked = self._link_original(e)
            if t == "fee":
                self._exception("standalone_fee", CONFIRMED, e.currency, g, [e.event_id], "FEE",
                                f"Provider fee row {self._fmt(e)} not attached to a single transaction.",
                                f"Fee added to the bridge: {g}.",
                                "Confirm the fee type and post it to the correct expense account.",
                                ["Provider invoice or fee description"], requires_action=False)
            elif t in ("chargeback_reversal", "refund_reversal"):
                self._exception(t, CONFIRMED, e.currency, g, [e.event_id], "R9",
                                f"{self._fmt(e)} returns funds to the balance" + (f"; it reverses {linked}." if linked else
                                "; its original event was not found in the supplied files."),
                                f"Reversal added to the bridge: {g}.",
                                "Record the reversal against the original event.",
                                [] if linked else [f"Original event for reference {e.original_ref or e.transaction_ref}"])
            elif t in ("reserve_hold", "reserve_release"):
                self._exception("reserve_movement", CONFIRMED, e.currency, g, [e.event_id], "RESERVE",
                                f"{self._fmt(e)}: {'funds withheld into' if t == 'reserve_hold' else 'funds released from'} the provider reserve.",
                                f"Reserve movement added to the bridge: {g}.",
                                "Track the reserve balance and its expected release date.",
                                ["Provider reserve statement and release schedule"], requires_action=t == "reserve_hold")
            elif t == "adjustment":
                self._exception("unexpected_adjustment", SUPPORTED, e.currency, g, [e.event_id], "ADJ",
                                f"Provider adjustment {self._fmt(e)} with no further explanation in the report.",
                                f"Adjustment added to the bridge: {g}.",
                                "Ask the provider what the adjustment relates to.",
                                ["Provider explanation of the adjustment"])
        # Link refunds/chargebacks to originals for the evidence graph
        for e in provider + self.internal:
            if e.event_type in ("refund", "chargeback", "chargeback_reversal", "refund_reversal"):
                self._link_original(e)

    def _build_ref_index(self, events: list[Event]):
        self._ref_index: dict[tuple, list[str]] = defaultdict(list)
        for cand in events:
            for r in {cand.transaction_ref, cand.source_record_id}:
                if r:
                    self._ref_index[(cand.source, r)].append(cand.event_id)
            if cand.order_ref and cand.event_type == "sale":
                self._ref_index[(cand.source, cand.order_ref)].append(cand.event_id)
        self._link_set: set[tuple] = set()

    def _link_original(self, e: Event) -> str | None:
        ref = e.original_ref
        if not ref:
            return None
        for cid in self._ref_index.get((e.source, ref), []):
            if cid == e.event_id:
                continue
            rel = {"refund": "refund_of", "chargeback": "chargeback_of"}.get(e.event_type, "reversal_of")
            link = (e.event_id, cid, rel)
            if link not in self._link_set:
                self._link_set.add(link)
                self.links.append(link)
            return cid
        return None

    # -- step 3: batch layer ----------------------------------------------------
    def _batch_layer(self, provider: list[Event]) -> list[Event]:
        """Group provider events into settlement groups and tie them to payout rows.

        Returns payouts that are expected in the bank (failed ones excluded).
        """
        payouts = [e for e in provider if e.event_type == "payout"]
        failures = [e for e in provider if e.event_type == "payout_failure"]
        members = [e for e in provider if e.event_type not in PAYOUT_LAYER_TYPES]
        groups: dict[tuple, list[Event]] = defaultdict(list)
        unbatched: list[Event] = []
        for e in members:
            if e.batch_ref:
                groups[(e.currency, "batch", e.batch_ref)].append(e)
            elif e.payout_ref:
                groups[(e.currency, "payout", e.payout_ref)].append(e)
            else:
                unbatched.append(e)
        for e in unbatched:
            self.contributions.append(Contribution(e.currency, "unbatched_provider_events", INSUFFICIENT, -e.amount_minor, [e.event_id]))
        if unbatched:
            for cur in sorted({e.currency for e in unbatched}):
                ids = [e.event_id for e in unbatched if e.currency == cur]
                total = sum(e.amount_minor for e in unbatched if e.currency == cur)
                self._exception("unbatched_provider_events", INSUFFICIENT, cur, 0, ids, "R2",
                                f"{len(ids)} provider events (net {total} minor units) carry no batch or payout reference, "
                                "so they cannot be tied to a payout.",
                                f"Removed from the payout bridge: {-total} (recorded in the 'unbatched_provider_events' line).",
                                "Obtain the settlement batch or payout reference for these events.",
                                ["Settlement batch / payout reference for each event"], contribute=False, consume=False)
        failed_refs = {}
        for f in failures:
            key = f.payout_ref or f.transaction_ref
            if key:
                failed_refs.setdefault(key, []).append(f)
        group_payouts: dict[tuple, list[Event]] = defaultdict(list)
        orphan_payouts: list[Event] = []
        for p in payouts:
            hits = []
            if p.batch_ref and (p.currency, "batch", p.batch_ref) in groups:
                hits.append((p.currency, "batch", p.batch_ref))
            if p.payout_ref:
                if (p.currency, "payout", p.payout_ref) in groups:
                    hits.append((p.currency, "payout", p.payout_ref))
                for gk, evs in groups.items():
                    if gk[0] == p.currency and gk[1] == "batch" and any(e.payout_ref == p.payout_ref for e in evs) and gk not in hits:
                        hits.append(gk)
            if len(hits) == 1:
                group_payouts[hits[0]].append(p)
            else:
                orphan_payouts.append(p)
        expected_in_bank: list[Event] = []
        for gk in sorted(groups):
            evs = groups[gk]
            cur = gk[0]
            net = sum(e.amount_minor for e in evs)
            ps = sorted(group_payouts.get(gk, []), key=lambda x: x.event_id)
            b = Batch(f"{gk[1]}:{gk[2]}", cur, sorted(e.event_id for e in evs), net, [p.event_id for p in ps])
            self.batches.append(b)
            for e in evs:
                self.links.append((e.event_id, b.key, "member_of_batch"))
            for p in ps:
                self.links.append((b.key, p.event_id, "paid_out_by"))
            if not ps:
                b.status = "not_paid_out"
                conflicted = sorted(
                    c for c in self.conflicted_payouts
                    if self.events[c].currency == cur and (
                        (gk[1] == "batch" and self.events[c].batch_ref == gk[2])
                        or (gk[1] == "payout" and self.events[c].payout_ref == gk[2])
                        or (self.events[c].payout_ref and any(e.payout_ref == self.events[c].payout_ref for e in evs))))
                if conflicted:
                    self._exception("settled_not_paid_out", AMBIGUOUS, cur, -net, b.event_ids, "R2",
                                    f"Settlement group {b.key} (net {net} minor units) is referenced by conflicting payout "
                                    f"rows {', '.join(conflicted)}; no payout is assumed until the conflict is resolved.",
                                    f"Group net removed from the payout bridge: {-net}.",
                                    "Determine which payout row is authoritative.",
                                    [f"Provider payout record for {b.key}"], consume=False)
                    continue
                self._exception("settled_not_paid_out", SUPPORTED, cur, -net, b.event_ids, "R2",
                                f"Settlement group {b.key} has net {net} minor units but no payout record in the provider file.",
                                f"Group net removed from the payout bridge: {-net}.",
                                f"Check whether a payout for {b.key} was created after the report period.",
                                [f"Payout record for {b.key}"], consume=False)
                continue
            paid = sum(-p.gross_minor for p in ps)
            diff = paid - net
            if diff == 0:
                b.status = "consistent"
            else:
                b.status = "payout_differs"
                partial = 0 < paid < net
                self._exception("partial_payout" if partial else "batch_payout_difference",
                                SUPPORTED if partial else UNEXPLAINED, cur, diff, b.event_ids + [p.event_id for p in ps], "R2",
                                f"Settlement group {b.key}: events net to {net} minor units but payouts total {paid}.",
                                f"payouts {paid} - group net {net} = {diff}",
                                "Ask the provider for the payout breakdown of this group" + (" and the date of the remaining payout." if partial else "."),
                                [f"Provider payout breakdown for {b.key}"], consume=False)
        for p in orphan_payouts:
            amt = -p.gross_minor
            self._exception("payout_without_settlement_detail", INSUFFICIENT, p.currency, amt, [p.event_id], "R2",
                            f"Payout {self._fmt(p)} cannot be tied to exactly one settlement group in the provider file.",
                            f"Payout amount added to the bridge without supporting events: {amt}.",
                            "Obtain the itemised settlement report for this payout.",
                            [f"Itemised settlement report for payout {p.payout_ref or p.event_id}"], consume=False)
        for p in sorted(payouts, key=lambda x: x.event_id):
            fails = [f for f in failed_refs.get(p.payout_ref or "", []) if f.currency == p.currency]
            if not fails:
                expected_in_bank.append(p)
                continue
            paid = -p.gross_minor
            returned = sum(f.gross_minor for f in fails)
            fids = [f.event_id for f in fails]
            for f in fails:
                self.links.append((f.event_id, p.event_id, "failure_of"))
            if returned == paid:
                self._exception("failed_payout", CONFIRMED, p.currency, -paid, [p.event_id] + fids, "R9",
                                f"Payout {self._fmt(p)} failed; the provider returned {returned} minor units to the balance.",
                                f"Failed payout removed from the bank expectation: {-paid}.",
                                "Check the bank details on file with the provider and when the funds will be paid out again.",
                                ["Provider payout failure reason", "Retried payout reference"])
            elif 0 < returned < paid:
                self._exception("failed_payout", CONFIRMED, p.currency, -returned, fids, "R9",
                                f"Payout {self._fmt(p)} partly failed: {returned} of {paid} minor units were returned to the "
                                f"provider balance; {paid - returned} minor units are still expected in the bank.",
                                f"Returned amount removed from the bank expectation: {-returned}.",
                                "Ask the provider why part of the payout was returned and when it will be paid out again.",
                                ["Provider payout failure reason", "Retried payout reference"])
                self.payout_expected[p.event_id] = paid - returned
                expected_in_bank.append(p)
            else:
                self._exception("payout_failure_difference", INSUFFICIENT, p.currency, -paid, [p.event_id] + fids, "R9",
                                f"Payout {self._fmt(p)} of {paid} minor units has failure rows returning {returned} minor units, "
                                "which is more than was paid out (or not positive).",
                                f"Payout removed from the bank expectation: {-paid}.",
                                "Ask the provider to explain the payout failure amounts.",
                                ["Provider payout failure detail"])
        for f in failures:
            if f.event_id not in self.consumed:
                if f.event_id:
                    self._exception("payout_failure_unlinked", INSUFFICIENT, f.currency, 0, [f.event_id], "R9",
                                    f"Payout failure {self._fmt(f)} does not reference a payout in the provider file.",
                                    "No bridge effect (payout-layer record).",
                                    "Identify which payout failed.", ["Payout reference for the failure"], contribute=False)
        return expected_in_bank

    # -- step 4: payout layer -----------------------------------------------------
    def _payout_layer(self, payouts: list[Event], bank: list[Event]):
        tol = self.cfg.rounding_tolerance_minor
        open_p = {p.event_id: p for p in payouts}
        open_b = {b.event_id: b for b in bank}
        tok = {b.event_id: _tokens(b.description) | _tokens(b.source_record_id) for b in bank}
        txt = {b.event_id: f"{b.description or ''} {b.source_record_id or ''}".lower() for b in bank}
        refs_in_bank: dict[str, list[str]] = defaultdict(list)   # bank id -> payout ids referenced
        bank_for_payout: dict[str, list[str]] = defaultdict(list)
        for p in payouts:
            if not p.payout_ref or len(p.payout_ref) < MIN_PAYOUT_REF_LEN:
                continue
            for b in bank:
                if _ref_in_text(p.payout_ref, tok[b.event_id], txt[b.event_id]):
                    refs_in_bank[b.event_id].append(p.event_id)
                    bank_for_payout[p.event_id].append(b.event_id)
        handled_bank = set()
        for bid in sorted(refs_in_bank):
            if bid in handled_bank:
                continue
            pids = sorted(refs_in_bank[bid])
            # Collect the full reference-linked component (payouts <-> bank lines)
            comp_p, comp_b = set(pids), {bid}
            changed = True
            while changed:
                changed = False
                for p in list(comp_p):
                    for b in bank_for_payout[p]:
                        if b not in comp_b:
                            comp_b.add(b); changed = True
                for b in list(comp_b):
                    for p in refs_in_bank[b]:
                        if p not in comp_p:
                            comp_p.add(p); changed = True
            handled_bank |= comp_b
            P, B = sorted(comp_p), sorted(comp_b)
            curs = {self.events[x].currency for x in P + B}
            if len(curs) > 1:
                for x in P + B:
                    e = self.events[x]
                    self._exception("currency_mismatch", INSUFFICIENT, e.currency,
                                    -self._expected(e) if e.event_type == "payout" else e.gross_minor,
                                    [x], "R3", f"Payout reference links {', '.join(P + B)} across currencies {sorted(curs)}; not converted.",
                                    "Each side kept in its own currency bridge.",
                                    "Obtain the conversion rate and date applied by the bank or provider.",
                                    ["FX rate, source and date"])
                    open_p.pop(x, None); open_b.pop(x, None)
                continue
            cur = curs.pop()
            if len(P) > 1 and len(B) > 1:
                continue  # many-to-many by reference: left for the ambiguity stage
            kind = "one_to_one" if len(P) == len(B) == 1 else ("one_to_many" if len(P) == 1 else "many_to_one")
            rule = {"one_to_one": "R3", "one_to_many": "R6", "many_to_one": "R7"}[kind]
            pt = sum(self._expected(self.events[x]) for x in P)
            bt = sum(self.events[x].gross_minor for x in B)
            for x in P:
                open_p.pop(x, None)
            for x in B:
                open_b.pop(x, None)
            if pt == bt:
                self._match("payout", rule, kind, CONFIRMED, cur, P, B)
            else:
                d = bt - pt
                for a in P:
                    for b in B:
                        self.links.append((a, b, f"linked:{rule}"))
                if tol and abs(d) <= tol:
                    cat, st = "rounding_difference", SUPPORTED
                elif 0 < bt < pt:
                    cat, st = "partial_payout_receipt", SUPPORTED
                else:
                    cat, st = "payout_bank_difference", UNEXPLAINED
                self._exception(cat, st, cur, d, P + B, rule,
                                f"Payout(s) {', '.join(P)} and bank line(s) {', '.join(B)} share a payout reference but differ: "
                                f"expected {pt}, received {bt} minor units.",
                                f"bank {bt} - payout {pt} = {d}",
                                "Ask the bank whether charges were deducted or the transfer was split.",
                                ["Bank transfer detail (charges, intermediary deductions)"])
        # R5 amount/date candidates
        self._candidate_stage(
            sorted(open_p.values(), key=lambda e: e.event_id),
            sorted([b for b in open_b.values() if b.gross_minor > 0], key=lambda e: e.event_id),
            layer="payout", key=None, window=self.cfg.match_window_days,
            left_amount=self._expected, date_of=lambda p: p.settlement_date or p.date,
        )
        lag_start = self.as_of - dt.timedelta(days=self.cfg.payout_lag_days)
        for p in sorted(open_p.values(), key=lambda e: e.event_id):
            if p.event_id in self.consumed:
                continue
            amt = -self._expected(p)  # negative: expected cash not in bank
            pdate = p.settlement_date or p.date
            if pdate and pdate > lag_start:
                self._exception("payout_in_transit", SUPPORTED, p.currency, amt, [p.event_id], "TIMING",
                                f"Payout {self._fmt(p)} dated {pdate} is within {self.cfg.payout_lag_days} days of {self.as_of}; it may still be in transit.",
                                f"Payout removed from the bank expectation: {amt}.",
                                "Check the next bank statement.", [f"Bank statement after {self.as_of}"])
            else:
                self._exception("payout_not_received", UNEXPLAINED, p.currency, amt, [p.event_id], "UNMATCHED",
                                f"Payout {self._fmt(p)} has no matching bank line.",
                                f"Payout removed from the bank expectation: {amt}.",
                                f"Ask the provider for the trace ID of payout {p.payout_ref or p.event_id} and ask the bank to locate it.",
                                [f"Payout trace ID / bank confirmation for {p.payout_ref or p.event_id}"])
        for b in sorted(open_b.values(), key=lambda e: e.event_id):
            if b.event_id in self.consumed:
                continue
            self._exception("unmatched_bank_line", UNEXPLAINED if b.gross_minor > 0 else INSUFFICIENT, b.currency,
                            b.gross_minor, [b.event_id], "UNMATCHED",
                            f"Bank line {self._fmt(b)} ('{(b.description or '')[:80]}') matches no provider payout.",
                            f"Bank amount added to the bridge: {b.gross_minor}.",
                            "Identify the sender and purpose of this bank movement.",
                            ["Bank transaction detail (sender, remittance information)"])

    # -- run ---------------------------------------------------------------------
    def run(self) -> Result:
        internal, i_nm = self._duplicates(self.internal, Source.INTERNAL)
        provider, p_nm = self._duplicates(self.provider, Source.PROVIDER)
        bank, b_nm = self._duplicates(self.bank, Source.BANK)
        self.provider_effective = provider
        self._build_ref_index(provider + internal)
        self._transaction_layer([e for e in internal if e.event_id not in i_nm and e.event_id not in self.consumed],
                                [e for e in provider if e.event_id not in p_nm])
        self._fees_and_other(provider)
        self.conflicted_payouts = {e.event_id for e in provider if e.event_id in p_nm and e.event_type in PAYOUT_LAYER_TYPES}
        expected = self._batch_layer([e for e in provider if e.event_id not in self.conflicted_payouts])
        self._payout_layer(expected, [b for b in bank if b.event_id not in b_nm])
        totals = self._totals()
        invariants = self._check_invariants(totals)
        return Result(self.cfg, self.as_of, self.events, self.matches, self.exceptions, self.contributions,
                      self.batches, self.links, totals, invariants, self.issues, self.out_of_scope)

    def _totals(self) -> dict[str, dict[str, int]]:
        totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for e in self.internal:
            totals[e.currency]["internal"] += e.gross_minor
            totals[e.currency]["internal_" + e.event_type] += e.gross_minor
        for e in self.provider_effective:
            t = totals[e.currency]
            if e.event_type in PAYOUT_LAYER_TYPES:
                t["provider_" + e.event_type] += e.gross_minor
            else:
                t["provider_net"] += e.amount_minor
                t["provider_gross_" + e.event_type] += e.gross_minor
                t["provider_fees"] += (e.fee_minor or 0) + (e.gross_minor if e.event_type == "fee" else 0)
                t["provider_count"] += 1
        for e in self.bank:
            totals[e.currency]["bank"] += e.gross_minor
        for c in self.contributions:
            totals[c.currency]["bridge_contributions"] += c.amount
        for cur in totals:
            totals[cur].setdefault("internal", 0)
            totals[cur].setdefault("bank", 0)
        return {k: dict(v) for k, v in sorted(totals.items())}

    def _check_invariants(self, totals) -> list[dict]:
        inv = []

        def add(name, passed, detail):
            inv.append({"invariant": name, "passed": bool(passed), "detail": detail})

        # 1. No event consumed twice (enforced at consumption time; re-verified here)
        seen: dict[str, str] = {}
        double = []
        for m in self.matches:
            for i in m.left_ids + m.right_ids:
                if i in seen:
                    double.append(i)
                seen[i] = m.match_id
        add("no_double_consumption", not double, f"{len(double)} events in more than one match")
        # 2. Confirmed findings have evidence
        bad = [x.exception_id for x in self.exceptions if x.status == CONFIRMED and not x.record_ids]
        add("confirmed_requires_evidence", not bad, f"{len(bad)} confirmed exceptions without source records")
        # 3. Currency integrity of matches
        badc = [m.match_id for m in self.matches if len({self.events[i].currency for i in m.left_ids + m.right_ids}) != 1]
        add("matches_single_currency", not badc, f"{len(badc)} matches span currencies")
        # 4. Bridge identity per currency (independent totals)
        failures = []
        for cur, t in totals.items():
            lhs = t.get("internal", 0) + t.get("bridge_contributions", 0)
            if lhs != t.get("bank", 0):
                failures.append(f"{cur}: internal {t.get('internal', 0)} + contributions {t.get('bridge_contributions', 0)} != bank {t.get('bank', 0)}")
        add("bridge_identity", not failures, "; ".join(failures) or "holds for every currency")
        # 5. Every valid event is classified (matched, excepted or carried in a fee/batch line)
        classified = set(self.consumed)
        for c in self.contributions:
            classified |= set(c.event_ids)
        for x in self.exceptions:
            classified |= set(x.record_ids)
        for b in self.batches:
            classified |= set(b.event_ids)
        unclassified = sorted(set(self.events) - classified)
        add("every_event_classified", not unclassified, f"{len(unclassified)} unclassified: {unclassified[:5]}")
        # 6. Statuses are from the documented vocabulary
        badst = [x.exception_id for x in self.exceptions if x.status not in STATUSES]
        add("known_evidence_statuses", not badst, f"{len(badst)} unknown statuses")
        return inv


def reconcile(internal, provider, bank, cfg: RunConfig, issues=None) -> Result:
    return Reconciler(internal, provider, bank, cfg, issues).run()
