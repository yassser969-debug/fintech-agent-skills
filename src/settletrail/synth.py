"""Seeded synthetic data generator with ground truth.

All data is fictitious. Each profile writes internal.csv, provider (CSV or XLSX), bank.csv,
settletrail.toml and ground_truth.json. Ground truth records:

* ``true_pairs``: internal/provider event pairs that really belong together;
* ``true_payout_links``: provider payout/bank line pairs that really belong together;
* ``expected``: injected scenarios with the category the engine should report and the
  records involved. Event IDs follow the engine convention (prefix + file row number).
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import random
from dataclasses import dataclass, field
from pathlib import Path

from . import money

PROFILES = {
    "basic": "SAR, one provider, the common reconciliation problems",
    "advanced": "EUR and USD: reserves, failed and split payouts, combined deposits, currency mismatch",
    "precision": "KWD (3 decimals) and JPY (0 decimals)",
    "arabic": "SAR with Arabic headers, Arabic-Indic digits and a two-sheet XLSX provider report",
    "adversarial": "Equal amounts, conflicting references, duplicates and spreadsheet-formula text",
    "large": "Clean high-volume SAR data for benchmarks (use --size)",
}
DEFAULT_SIZE = {"basic": 60, "advanced": 80, "precision": 40, "arabic": 40, "adversarial": 40, "large": 10_000}
START = dt.date(2026, 3, 1)
DAYS = 28
AS_OF = START + dt.timedelta(days=DAYS - 1)

# Header sets
EN_INTERNAL = ["order_id", "transaction_id", "original_ref", "type", "amount", "currency", "date", "recorded_fee"]
EN_PROVIDER = ["record_id", "transaction_id", "order_id", "original_ref", "type", "gross", "fee", "net", "currency",
               "date", "settlement_date", "batch", "payout_id"]
EN_BANK = ["date", "value_date", "description", "amount", "currency"]
AR_INTERNAL = ["رقم الطلب", "رقم العملية", "المرجع الأصلي", "نوع العملية", "المبلغ", "العملة", "التاريخ", "الرسوم المسجلة"]
AR_PROVIDER = ["رقم السجل", "رقم العملية", "رقم الطلب", "المرجع الأصلي", "نوع العملية", "المبلغ الإجمالي", "الرسوم",
               "الصافي", "العملة", "التاريخ", "تاريخ التسوية", "رقم الدفعة", "رقم التحويل"]
AR_BANK = ["التاريخ", "تاريخ القيمة", "البيان", "المبلغ", "العملة"]
AR_TYPES = {"sale": "بيع", "refund": "استرداد", "chargeback": "اعتراض", "payout": "تحويل", "fee": "رسوم"}
AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


@dataclass
class Row:
    key: str
    date: dt.date
    values: dict
    order: int = 0


@dataclass
class Book:
    rng: random.Random
    table: money.CurrencyTable
    internal: list[Row] = field(default_factory=list)
    provider: list[Row] = field(default_factory=list)
    bank: list[Row] = field(default_factory=list)
    true_pairs: list[tuple[str, str]] = field(default_factory=list)
    payout_links: list[tuple[str, str]] = field(default_factory=list)
    expected: list[dict] = field(default_factory=list)
    expect_dq: list[tuple] = field(default_factory=list)
    _n: int = 0

    def key(self, prefix):
        self._n += 1
        return f"{prefix}{self._n}"

    def fmt(self, minor, cur):
        return str(money.minor_to_decimal(minor, cur, self.table))

    def add(self, side, date, **values):
        k = self.key(side[0])
        row = Row(k, date, values, self._n)
        getattr(self, side).append(row)
        return k

    def expect(self, category, keys, status=None, note=""):
        self.expected.append({"category": category, "keys": list(keys), "status": status, "note": note})


def _fee(amount, exp, rate_bp=250):
    return -(amount * rate_bp // 10_000 + 10 ** exp)


def _amount(rng, exp, lo=20, hi=2000):
    major = rng.randint(lo, hi)
    frac = rng.randint(0, 10 ** exp - 1) if exp else 0
    return major * 10 ** exp + frac


class Generator:
    def __init__(self, profile, seed, size):
        self.profile = profile
        self.rng = random.Random(f"{profile}:{seed}")
        self.size = size or DEFAULT_SIZE[profile]
        self.book = Book(self.rng, money.CurrencyTable.default())
        self.batches: dict[tuple, list[str]] = {}
        self.batch_net: dict[tuple, int] = {}
        self.order_no = 0

    # -- primitives ----------------------------------------------------------------
    def order(self, cur, day, amount=None, *, provider=True, internal=True, with_refs=True, recorded_fee=True,
              psp_amount=None, psp_fee=None, batch_day=None):
        b = self.book
        exp = b.table.exponent(cur)
        self.order_no += 1
        oid, tid = f"ORD-{self.order_no:06d}", f"TX{self.rng.randrange(16**10):010X}"
        amount = amount if amount is not None else _amount(self.rng, exp)
        fee = _fee(amount, exp)
        ik = pk = None
        if internal:
            ik = b.add("internal", day, order_id=oid, transaction_id=tid, type="sale", amount=amount, currency=cur,
                       recorded_fee=-fee if recorded_fee else None)
        if provider:
            gross = psp_amount if psp_amount is not None else amount
            pfee = psp_fee if psp_fee is not None else _fee(gross, exp)
            pk = self.psp(cur, day, "sale", gross, pfee, transaction_id=tid if with_refs else None,
                          order_id=oid if with_refs else None, batch_day=batch_day)
        if ik and pk and with_refs:
            b.true_pairs.append((ik, pk))
        return ik, pk, oid, tid, amount

    def psp(self, cur, day, typ, gross, fee, *, batch_day=None, **refs):
        b = self.book
        bd = batch_day or day
        bkey = (cur, bd)
        batch = f"B-{bd:%Y%m%d}-{cur}"
        net = gross + (fee or 0)
        pk = b.add("provider", day, record_id=None, type=typ, gross=gross, fee=fee, net=net, currency=cur,
                   settlement_date=bd + dt.timedelta(days=2), batch=batch, **refs)
        self.batches.setdefault(bkey, []).append(pk)
        self.batch_net[bkey] = self.batch_net.get(bkey, 0) + net
        return pk

    def payouts(self, *, skip_bank=(), bank_override=None):
        """One payout per batch, paid two days later, credited one day after that."""
        b = self.book
        bank_override = bank_override or {}
        out = {}
        for (cur, bd) in sorted(self.batches):
            net = self.batch_net[(cur, bd)]
            if net <= 0:
                continue
            pdate = bd + dt.timedelta(days=2)
            if pdate > AS_OF:
                continue
            ref = f"PO{bd:%m%d}{cur}{self.rng.randrange(10**4):04d}"
            pk = b.add("provider", pdate, record_id=None, type="payout", gross=-net, fee=None, net=-net, currency=cur,
                       settlement_date=pdate, batch=f"B-{bd:%Y%m%d}-{cur}", payout_id=ref)
            out[(cur, bd)] = (pk, ref, net, pdate)
            bdate = pdate + dt.timedelta(days=1)
            if (cur, bd) in skip_bank or bdate > AS_OF:
                if bdate > AS_OF or (cur, bd) in skip_bank:
                    status = "payout_in_transit" if pdate > AS_OF - dt.timedelta(days=3) else "payout_not_received"
                    b.expect(status, [pk])
                continue
            if (cur, bd) in bank_override:
                bank_override[(cur, bd)](pk, ref, net, bdate)
                continue
            bk = b.add("bank", bdate, description=f"CARD SETTLEMENT {ref}", amount=net, currency=cur)
            b.payout_links.append((pk, bk))
        return out

    # -- profiles ------------------------------------------------------------------
    def clean_days(self, cur, n, last_day=None):
        last_day = last_day or AS_OF - dt.timedelta(days=4)
        span = (last_day - START).days + 1
        made = []
        for i in range(n):
            day = START + dt.timedelta(days=i % span)
            made.append(self.order(cur, day))
        return made

    def pick(self, made, used):
        while True:
            m = self.rng.choice(made)
            if m[0] not in used:
                used.add(m[0])
                return m

    def basic(self, cur="SAR"):
        b = self.book
        exp = b.table.exponent(cur)
        made = self.clean_days(cur, self.size)
        used: set = set()
        one = 10 ** exp
        # fee above the recorded fee
        d = START + dt.timedelta(days=3)
        ik, pk, *_ = self.order(cur, d, 500 * one, psp_fee=_fee(500 * one, exp) - 150 * one // 100)
        b.expect("fee_difference", [ik, pk], "confirmed")
        # internal sale missing at the provider (old)
        ik, *_ = self.order(cur, START + dt.timedelta(days=5), provider=False)
        b.expect("missing_provider_record", [ik], "unexplained")
        # recent sales, not yet settled (timing)
        for k in range(2):
            ik, *_ = self.order(cur, AS_OF - dt.timedelta(days=k), provider=False)
            b.expect("settlement_timing", [ik], "supported_unconfirmed")
        # provider refund not recorded internally
        m = self.pick(made, used)
        rk = self.psp(cur, START + dt.timedelta(days=10), "refund", -(m[4] // 2), 0,
                      transaction_id=f"RF{m[3][2:]}", order_id=m[2], original_ref=m[3])
        b.expect("refund_missing_internal", [rk], "confirmed")
        # refund recorded in both systems
        m = self.pick(made, used)
        rd = START + dt.timedelta(days=12)
        rik = b.add("internal", rd, order_id=m[2], transaction_id=f"RF{m[3][2:]}", original_ref=m[3], type="refund",
                    amount=-(m[4] // 4), currency=cur, recorded_fee=None)
        rpk = self.psp(cur, rd, "refund", -(m[4] // 4), 0, transaction_id=f"RF{m[3][2:]}", order_id=m[2], original_ref=m[3])
        b.true_pairs.append((rik, rpk))
        # chargeback with fee
        m = self.pick(made, used)
        ck = self.psp(cur, START + dt.timedelta(days=14), "chargeback", -m[4], -15 * one,
                      transaction_id=f"CB{m[3][2:]}", original_ref=m[3])
        b.expect("chargeback", [ck], "confirmed")
        # duplicated internal export row
        m = self.pick(made, used)
        src = next(r for r in b.internal if r.key == m[0])
        dk = b.add("internal", src.date, **dict(src.values))
        b.expect("duplicate_record", [dk], "confirmed")
        # partial settlement (partial capture)
        ik, pk, *_ = self.order(cur, START + dt.timedelta(days=8), 800 * one, psp_amount=600 * one)
        b.true_pairs.remove((ik, pk))
        b.expect("partial_settlement", [ik, pk], "supported_unconfirmed")
        # amount mismatch
        ik, pk, *_ = self.order(cur, START + dt.timedelta(days=9), 300 * one, psp_amount=305 * one)
        b.true_pairs.remove((ik, pk))
        b.expect("amount_mismatch", [ik, pk], "unexplained")
        # provider sale with no internal record
        pk = self.psp(cur, START + dt.timedelta(days=11), "sale", 123 * one, _fee(123 * one, exp),
                      transaction_id="TXNOINTERNAL01", order_id="ORD-UNKNOWN")
        b.expect("missing_internal_record", [pk], "supported_unconfirmed")
        # sale settled without references -> unique amount/date candidate (supported, not confirmed)
        ik, pk, *_ = self.order(cur, START + dt.timedelta(days=6), 777 * one + 7 * one // 100, with_refs=False)
        b.expect("candidate_match", [ik, pk], "supported_unconfirmed")
        b.true_pairs.append((ik, pk))
        # bank: deduction on one payout, unexplained credit, one payout in transit
        charge_day = START + dt.timedelta(days=4)

        def deducted(pk, ref, net, bdate):
            bk = b.add("bank", bdate, description=f"CARD SETTLEMENT {ref}", amount=net - 25 * one, currency=cur)
            b.expect("partial_payout_receipt", [pk, bk], "supported_unconfirmed")
        b.add("bank", START + dt.timedelta(days=15), description="INCOMING TRANSFER 88213", amount=412 * one, currency=cur)
        b.expect("unmatched_bank_line", [b.bank[-1].key], "unexplained")
        self._last_bank_skip = {(cur, AS_OF - dt.timedelta(days=4))}
        self.payouts(skip_bank=self._last_bank_skip, bank_override={(cur, charge_day): deducted})

    def advanced(self):
        b = self.book
        made = {c: self.clean_days(c, self.size // 2) for c in ("EUR", "USD")}
        one = 100
        # reserve hold and release
        rh = self.psp("EUR", START + dt.timedelta(days=2), "reserve_hold", -250 * one, None)
        rr = self.psp("EUR", START + dt.timedelta(days=16), "reserve_release", 250 * one, None)
        b.expect("reserve_movement", [rh], "confirmed")
        b.expect("reserve_movement", [rr], "confirmed")
        # chargeback followed by a chargeback reversal (merchant won the dispute)
        m = self.rng.choice(made["EUR"])
        cb = self.psp("EUR", START + dt.timedelta(days=10), "chargeback", -m[4], -15 * one,
                      transaction_id=f"CB{m[3][2:]}", original_ref=m[3])
        cr = self.psp("EUR", START + dt.timedelta(days=15), "chargeback_reversal", m[4], 0,
                      transaction_id=f"CR{m[3][2:]}", original_ref=m[3])
        b.expect("chargeback", [cb], "confirmed")
        b.expect("chargeback_reversal", [cr], "confirmed")
        # provider adjustment
        ak = self.psp("USD", START + dt.timedelta(days=7), "adjustment", -12 * one, None)
        b.expect("unexpected_adjustment", [ak], "supported_unconfirmed")
        # currency mismatch on one reference
        self.order_no += 1
        oid, tid = f"ORD-{self.order_no:06d}", "TXFXMISMATCH01"
        ik = b.add("internal", START + dt.timedelta(days=5), order_id=oid, transaction_id=tid, type="sale",
                   amount=100 * one, currency="EUR", recorded_fee=None)
        pk = self.psp("USD", START + dt.timedelta(days=5), "sale", 108 * one, _fee(108 * one, 2), transaction_id=tid, order_id=oid)
        b.expect("currency_mismatch", [ik], "insufficient_evidence")
        b.expect("currency_mismatch", [pk], "insufficient_evidence")
        # 1:N partial captures that add up
        self.order_no += 1
        oid, tid = f"ORD-{self.order_no:06d}", "TXSPLITCAPT01"
        d = START + dt.timedelta(days=9)
        ik = b.add("internal", d, order_id=oid, transaction_id=None, type="sale", amount=900 * one, currency="EUR", recorded_fee=None)
        p1 = self.psp("EUR", d, "sale", 500 * one, _fee(500 * one, 2), order_id=oid, transaction_id="TXCAPA01")
        p2 = self.psp("EUR", d, "sale", 400 * one, _fee(400 * one, 2), order_id=oid, transaction_id="TXCAPB01")
        b.true_pairs += [(ik, p1), (ik, p2)]
        # payouts: split deposit (EUR day 6), combined deposit (USD days 7 and 8), one failed payout (EUR day 12)
        split_day, comb = START + dt.timedelta(days=6), (START + dt.timedelta(days=7), START + dt.timedelta(days=8))
        fail_day = START + dt.timedelta(days=12)
        pending = {}

        def split(pk, ref, net, bdate):
            a = net // 3
            k1 = b.add("bank", bdate, description=f"SEPA CREDIT {ref} PART 1", amount=a, currency="EUR")
            k2 = b.add("bank", bdate, description=f"SEPA CREDIT {ref} PART 2", amount=net - a, currency="EUR")
            b.payout_links += [(pk, k1), (pk, k2)]

        def combined(pk, ref, net, bdate):
            pending[pk] = (ref, net, bdate)
            if len(pending) == 2:
                refs = " ".join(v[0] for v in pending.values())
                bk = b.add("bank", max(v[2] for v in pending.values()), description=f"WIRE {refs}",
                           amount=sum(v[1] for v in pending.values()), currency="USD")
                b.payout_links += [(k, bk) for k in pending]

        def failed(pk, ref, net, bdate):
            fk = b.add("provider", bdate, record_id=None, type="payout_failure", gross=net, fee=None, net=net,
                       currency="EUR", settlement_date=bdate, batch=None, payout_id=ref)
            b.expect("failed_payout", [pk, fk], "confirmed")
        overrides = {("EUR", split_day): split, ("USD", comb[0]): combined, ("USD", comb[1]): combined,
                     ("EUR", fail_day): failed}
        self.payouts(bank_override=overrides)
        _ = made

    def precision(self):
        b = self.book
        self.clean_days("KWD", self.size // 2)
        self.clean_days("JPY", self.size // 2)
        # 1 fils difference on KWD and 1 yen on JPY: must be detected, never rounded away
        ik, pk, *_ = self.order("KWD", START + dt.timedelta(days=3), 12_345, psp_amount=12_344)
        b.true_pairs.remove((ik, pk))
        b.expect("partial_settlement", [ik, pk], "supported_unconfirmed", "1 fils short")
        ik, pk, *_ = self.order("JPY", START + dt.timedelta(days=3), 5_000, psp_amount=5_001)
        b.true_pairs.remove((ik, pk))
        b.expect("amount_mismatch", [ik, pk], "unexplained", "1 yen over")
        self.payouts()

    def arabic(self):
        self.basic_lite("SAR")

    def basic_lite(self, cur):
        b = self.book
        self.clean_days(cur, self.size)
        one = 100
        ik, pk, *_ = self.order(cur, START + dt.timedelta(days=3), 500 * one, psp_fee=_fee(500 * one, 2) - 2 * one)
        b.expect("fee_difference", [ik, pk], "confirmed")
        ik, *_ = self.order(cur, START + dt.timedelta(days=5), provider=False)
        b.expect("missing_provider_record", [ik], "unexplained")
        self.payouts()

    def adversarial(self):
        b = self.book
        cur, one = "SAR", 100
        self.clean_days(cur, self.size)
        # identical amounts on the same day without references -> must not be force-matched
        d = START + dt.timedelta(days=4)
        keys = []
        for _ in range(3):
            ik, pk, *_ = self.order(cur, d, 250 * one, with_refs=False)
            keys += [ik, pk]
        for k in keys:
            b.expect("ambiguous_match", [k], "ambiguous")
        # same transaction reference, different amounts in the internal file
        self.order_no += 1
        tid = "TXCONFLICT001"
        i1 = b.add("internal", START + dt.timedelta(days=6), order_id=f"ORD-{self.order_no:06d}", transaction_id=tid,
                   type="sale", amount=100 * one, currency=cur, recorded_fee=None)
        i2 = b.add("internal", START + dt.timedelta(days=6), order_id=f"ORD-{self.order_no:06d}B", transaction_id=tid,
                   type="sale", amount=140 * one, currency=cur, recorded_fee=None)
        p = self.psp(cur, START + dt.timedelta(days=6), "sale", 100 * one, _fee(100 * one, 2), transaction_id=tid)
        b.expect("conflicting_records", [i1], "ambiguous")
        b.expect("conflicting_records", [i2], "ambiguous")
        b.expect("missing_internal_record", [p], "supported_unconfirmed")
        # malformed internal rows: excluded and reported as data-quality errors, never reconciled
        b.add("internal", START + dt.timedelta(days=7), order_id="ORD-BAD-AMOUNT", transaction_id="TXBADAMT01",
              type="sale", amount=None, raw_amount="twelve", currency=cur, recorded_fee=None)
        b.expect_dq.append(("internal", b.internal[-1].key, "unparseable_amount"))
        b.add("internal", START + dt.timedelta(days=7), order_id="ORD-BAD-CCY", transaction_id="TXBADCCY01",
              type="sale", amount=50 * one, currency="XXQ", recorded_fee=None)
        b.expect_dq.append(("internal", b.internal[-1].key, "invalid_currency"))
        # offsetting differences: +5.00 on one order, -5.00 on another; both must stay visible
        ik1, pk1, *_ = self.order(cur, START + dt.timedelta(days=8), 410 * one, psp_amount=415 * one)
        ik2, pk2, *_ = self.order(cur, START + dt.timedelta(days=8), 620 * one, psp_amount=615 * one)
        for ik, pk in ((ik1, pk1), (ik2, pk2)):
            b.true_pairs.remove((ik, pk))
        b.expect("amount_mismatch", [ik1, pk1], "unexplained", "+5.00, offsets the next item")
        b.expect("partial_settlement", [ik2, pk2], "supported_unconfirmed", "-5.00, offsets the previous item")
        # spreadsheet formula text in a bank description
        b.add("bank", START + dt.timedelta(days=9), description='=HYPERLINK("http://example.invalid","click")',
              amount=19 * one, currency=cur)
        b.expect("unmatched_bank_line", [b.bank[-1].key], "unexplained", "formula text must be neutralised in outputs")
        self.payouts()

    def large(self):
        self.clean_days("SAR", self.size)
        self.payouts()


def generate(out_dir: Path, profile: str = "basic", seed: int = 7, size: int | None = None) -> dict:
    if profile not in PROFILES:
        raise ValueError(f"Unknown profile {profile!r}")
    if size is not None and size < 1:
        raise ValueError("size must be a positive number of orders")
    g = Generator(profile, seed, size)
    getattr(g, profile)()
    b = g.book
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    arabic = profile == "arabic"
    ids: dict[str, str] = {}

    def ordered(rows):
        return sorted(rows, key=lambda r: (r.date, r.order))

    def write_csv(name, header, rows, side_prefix, to_cells):
        with (out_dir / name).open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            for i, r in enumerate(ordered(rows), start=2):
                ids[r.key] = f"{side_prefix}-{i:06d}"
                w.writerow(to_cells(r))

    def num(minor, cur):
        if minor is None:
            return ""
        if not b.table.is_known(cur):
            return str(minor / 100)
        s = b.fmt(minor, cur)
        return s.translate(AR_DIGITS).replace(".", "٫") if arabic else s

    def dstr(d):
        if d is None:
            return ""
        s = d.isoformat()
        return s.translate(AR_DIGITS) if arabic else s

    def typ(t):
        return AR_TYPES.get(t, t) if arabic else t

    def internal_cells(r):
        v = r.values
        amount = v["raw_amount"] if v.get("raw_amount") else num(v["amount"], v["currency"])
        return [v["order_id"], v.get("transaction_id") or "", v.get("original_ref") or "", typ(v["type"]),
                amount, v["currency"], dstr(r.date), num(v.get("recorded_fee"), v["currency"])]

    def provider_cells(r, i):
        v = r.values
        cur = v["currency"]
        return [f"BT{i:07d}", v.get("transaction_id") or "", v.get("order_id") or "", v.get("original_ref") or "",
                typ(v["type"]), num(v["gross"], cur), num(v["fee"] if v["fee"] is not None else 0, cur),
                num(v["net"], cur), cur, dstr(r.date), dstr(v.get("settlement_date")), v.get("batch") or "",
                v.get("payout_id") or ""]

    def bank_cells(r):
        v = r.values
        return [dstr(r.date), dstr(r.date), v["description"], num(v["amount"], v["currency"]), v["currency"]]

    write_csv("internal.csv", AR_INTERNAL if arabic else EN_INTERNAL, b.internal, "INT", internal_cells)
    files = {"internal": "internal.csv", "bank": "bank.csv"}
    if arabic:
        from openpyxl import Workbook
        wb = Workbook()
        notes = wb.active
        notes.title = "ملاحظات"
        notes.append(["تقرير تسوية تجريبي - بيانات مصطنعة"])
        ws = wb.create_sheet("التسوية")
        ws.append(AR_PROVIDER)
        for i, r in enumerate(ordered(b.provider), start=2):
            ids[r.key] = f"PSP-{i:06d}"
            ws.append(provider_cells(r, i))
        wb.save(out_dir / "provider.xlsx")
        files["provider"] = "provider.xlsx"
    else:
        rows = ordered(b.provider)
        with (out_dir / "provider.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(EN_PROVIDER)
            for i, r in enumerate(rows, start=2):
                ids[r.key] = f"PSP-{i:06d}"
                w.writerow(provider_cells(r, i))
        files["provider"] = "provider.csv"
    write_csv("bank.csv", AR_BANK if arabic else EN_BANK, b.bank, "BNK", bank_cells)

    toml = [f"# Synthetic dataset '{profile}' (seed {seed}). All data is fictitious.", "[run]",
            f'as_of = "{AS_OF.isoformat()}"', "settlement_lag_days = 3", "payout_lag_days = 3", "match_window_days = 3", ""]
    if arabic:
        toml += ["[sources.provider]", 'sheet = "التسوية"', ""]
    if profile == "precision":
        # 3-decimal KWD amounts such as 34.088 are ambiguous without a declared separator.
        for src in ("internal", "provider", "bank"):
            toml += [f"[sources.{src}]", 'decimal_separator = "."', ""]
    toml += ["[review]", "materiality_minor = 10000", ""]
    (out_dir / "settletrail.toml").write_text("\n".join(toml), encoding="utf-8")

    def resolve(keys):
        return sorted(ids[k] for k in keys)

    truth = {
        "schema": "settletrail.ground_truth/1",
        "profile": profile, "description": PROFILES[profile], "seed": seed, "as_of": AS_OF.isoformat(),
        "files": files,
        "counts": {"internal": len(b.internal), "provider": len(b.provider), "bank": len(b.bank)},
        "true_pairs": sorted([ids[a], ids[c]] for a, c in b.true_pairs),
        "true_payout_links": sorted([ids[a], ids[c]] for a, c in b.payout_links),
        "expected": sorted(({"category": e["category"], "status": e["status"], "records": resolve(e["keys"]),
                             "note": e["note"]} for e in b.expected), key=lambda e: (e["category"], e["records"])),
        "expected_data_quality": sorted((({"source": s_, "row": int(ids[k].split("-")[1]), "code": c}) for s_, k, c in b.expect_dq),
                             key=lambda d: (d["source"], d["row"])),
    }
    (out_dir / "ground_truth.json").write_text(json.dumps(truth, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return truth


def evaluate(result, truth: dict) -> dict:
    """Compare an engine result with ground truth (precision, recall, false confirmations, detection)."""
    true_pairs = {tuple(p) for p in truth["true_pairs"]}
    true_links = {tuple(p) for p in truth["true_payout_links"]}
    conf, supp = set(), set()
    pconf, psupp = set(), set()
    for m in result.matches:
        pairs = {(a, c) for a in m.left_ids for c in m.right_ids}
        if m.layer == "transaction":
            (conf if m.status == "confirmed" else supp).update(pairs)
        else:
            (pconf if m.status == "confirmed" else psupp).update(pairs)
    detected = []
    for e in truth["expected"]:
        hit = any(x.category == e["category"] and set(e["records"]) <= set(x.record_ids) for x in result.exceptions)
        status_ok = any(x.category == e["category"] and set(e["records"]) <= set(x.record_ids) and
                        (e["status"] is None or x.status == e["status"]) for x in result.exceptions)
        detected.append({**e, "detected": hit, "status_matches": status_ok})

    def ratio(a, b):
        return None if not b else round(a / b, 6)
    dq_found = {(i.source, i.row, i.code) for i in result.issues}
    dq_expected = truth.get("expected_data_quality", [])
    dq_missed = [d for d in dq_expected if (d["source"], d["row"], d["code"]) not in dq_found]
    return {
        "data_quality": {"expected": len(dq_expected), "missed": dq_missed},
        "transaction_pairs": {
            "true": len(true_pairs), "confirmed": len(conf), "supported": len(supp),
            "false_confirmations": len(conf - true_pairs),
            "confirmed_precision": ratio(len(conf & true_pairs), len(conf)),
            "recall_confirmed": ratio(len(conf & true_pairs), len(true_pairs)),
            "recall_confirmed_or_supported": ratio(len((conf | supp) & true_pairs), len(true_pairs)),
        },
        "payout_links": {
            "true": len(true_links), "confirmed": len(pconf), "supported": len(psupp),
            "false_confirmations": len(pconf - true_links),
            "confirmed_precision": ratio(len(pconf & true_links), len(pconf)),
            "recall_confirmed_or_supported": ratio(len((pconf | psupp) & true_links), len(true_links)),
        },
        "injected_scenarios": {
            "total": len(detected), "detected": sum(d["detected"] for d in detected),
            "status_matches": sum(d["status_matches"] for d in detected),
            "missed": [d for d in detected if not d["detected"]],
            "status_mismatch": [d for d in detected if d["detected"] and not d["status_matches"]],
        },
    }
