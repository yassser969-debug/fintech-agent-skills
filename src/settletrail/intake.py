"""Read, map, validate and normalise source files into canonical events.

Design rules:

* Files are untrusted data. Cell text is never executed or interpreted as instructions.
* Ambiguity that could change a financial result (decimal separator, date order,
  sign convention, fee sign, worksheet choice) raises ``ClarificationRequired``
  instead of being guessed.
* Row-level problems exclude only that row and are recorded as data-quality issues.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from . import dates as dates_mod
from . import money
from .config import RunConfig, SourceConfig
from .model import (
    EVENT_TYPES_BY_SOURCE,
    NON_SETTLING_TYPES,
    Event,
    Issue,
    LoadedSource,
    Provenance,
    Source,
)


class IntakeError(ValueError):
    """The file cannot be processed at all."""


class ClarificationRequired(IntakeError):
    """Processing stopped because a material ambiguity needs a human decision."""

    def __init__(self, source: Source, field: str, question: str, options: list[str] | None = None):
        super().__init__(f"[{source.value}] {field}: {question}")
        self.source = source
        self.field = field
        self.question = question
        self.options = options or []

    def as_dict(self) -> dict:
        return {"source": self.source.value, "field": self.field, "question": self.question, "options": self.options}


# ---------------------------------------------------------------------------
# Header handling
# ---------------------------------------------------------------------------

def normalise_header(text) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).strip().lower()
    s = s.replace("ـ", "")  # Arabic tatweel
    s = re.sub(r"[\s_\-./()]+", " ", s)
    return s.strip()


def normalise_label(text) -> str:
    return re.sub(r"[\s_\-]+", "", normalise_header(text))


# Canonical field -> accepted header aliases (English and Arabic), already normalised.
ALIASES: dict[str, tuple[str, ...]] = {
    "source_record_id": ("record id", "row id", "line id", "id", "balance transaction id", "رقم السجل", "المعرف"),
    "transaction_ref": (
        "transaction ref", "transaction reference", "transaction id", "psp reference", "psp ref",
        "provider reference", "provider transaction id", "charge id", "payment id", "payment intent id",
        "مرجع العملية", "رقم العملية", "رقم المعاملة", "مرجع المعاملة",
    ),
    "order_ref": (
        "order ref", "order reference", "order id", "order number", "merchant reference", "invoice",
        "invoice number", "رقم الطلب", "مرجع الطلب", "رقم الفاتورة",
    ),
    "original_ref": (
        "original ref", "original reference", "original transaction", "original transaction id",
        "parent reference", "related transaction", "المرجع الأصلي", "العملية الأصلية",
    ),
    "event_type": (
        "type", "event type", "transaction type", "record type", "reporting category", "category",
        "نوع العملية", "النوع", "نوع الحركة",
    ),
    "gross": ("gross", "gross amount", "amount", "sale amount", "المبلغ الإجمالي", "المبلغ", "الإجمالي"),
    "fee": ("fee", "fees", "processing fee", "commission", "الرسوم", "رسوم المعالجة", "العمولة"),
    "net": ("net", "net amount", "صافي المبلغ", "الصافي"),
    "recorded_fee": ("recorded fee", "expected fee", "booked fee", "الرسوم المسجلة", "الرسوم المتوقعة"),
    "currency": ("currency", "currency code", "ccy", "العملة", "رمز العملة"),
    "transaction_date": (
        "date", "transaction date", "created", "created date", "booking date", "posting date",
        "التاريخ", "تاريخ العملية", "تاريخ المعاملة",
    ),
    "settlement_date": ("settlement date", "available on", "settled on", "تاريخ التسوية"),
    "value_date": ("value date", "تاريخ القيمة", "تاريخ الاستحقاق"),
    "batch_ref": ("batch", "batch ref", "batch number", "settlement batch", "settlement id", "رقم الدفعة", "دفعة التسوية"),
    "payout_ref": ("payout ref", "payout reference", "payout id", "automatic payout id", "transfer id", "مرجع التحويل", "رقم التحويل"),
    "merchant_id": ("merchant", "merchant id", "merchant account", "رقم التاجر", "التاجر"),
    "account_id": ("account", "account id", "account number", "iban", "رقم الحساب", "الحساب"),
    "description": ("description", "narrative", "details", "memo", "reference text", "البيان", "الوصف", "التفاصيل"),
    "credit": ("credit", "credit amount", "deposit", "دائن", "إيداع"),
    "debit": ("debit", "debit amount", "withdrawal", "مدين", "سحب"),
}

FIELDS_BY_SOURCE = {
    Source.INTERNAL: ("source_record_id", "transaction_ref", "order_ref", "original_ref", "event_type",
                      "gross", "recorded_fee", "currency", "transaction_date", "merchant_id"),
    Source.PROVIDER: ("source_record_id", "transaction_ref", "order_ref", "original_ref", "event_type",
                      "gross", "fee", "net", "currency", "transaction_date", "settlement_date",
                      "batch_ref", "payout_ref", "merchant_id"),
    Source.BANK: ("source_record_id", "transaction_date", "value_date", "gross", "credit", "debit",
                  "currency", "description", "account_id"),
}
REQUIRED = {
    Source.INTERNAL: ("event_type", "gross", "transaction_date"),
    Source.PROVIDER: ("event_type", "gross", "transaction_date"),
    Source.BANK: ("transaction_date",),
}
AMOUNT_FIELDS = ("gross", "fee", "net", "recorded_fee", "credit", "debit")
DATE_FIELDS = ("transaction_date", "settlement_date", "value_date")

# Raw type label (normalised with normalise_label) -> canonical type.
DEFAULT_TYPE_LABELS = {
    "sale": "sale", "sales": "sale", "charge": "sale", "payment": "sale", "capture": "sale",
    "captured": "sale", "settled": "sale", "order": "sale", "بيع": "sale", "مبيعات": "sale", "دفع": "sale",
    "refund": "refund", "refunded": "refund", "paymentrefund": "refund", "استرداد": "refund", "مرتجع": "refund",
    "chargeback": "chargeback", "dispute": "chargeback", "اعتراض": "chargeback",
    "chargebackreversal": "chargeback_reversal", "chargebackreversed": "chargeback_reversal",
    "disputereversal": "chargeback_reversal", "عكساعتراض": "chargeback_reversal",
    "refundreversal": "refund_reversal", "refundedreversed": "refund_reversal", "refundfailure": "refund_reversal",
    "fee": "fee", "fees": "fee", "processingfee": "fee", "رسوم": "fee",
    "adjustment": "adjustment", "depositcorrection": "adjustment", "تسوية": "adjustment",
    "reservehold": "reserve_hold", "reserveheld": "reserve_hold", "حجزاحتياطي": "reserve_hold",
    "reserverelease": "reserve_release", "reservereleased": "reserve_release", "إفراجاحتياطي": "reserve_release",
    "payout": "payout", "merchantpayout": "payout", "paidout": "payout", "تحويل": "payout",
    "payoutfailure": "payout_failure", "payoutreversal": "payout_failure", "payoutcancel": "payout_failure",
    "paidoutreversed": "payout_failure", "payoutfailed": "payout_failure",
}


# ---------------------------------------------------------------------------
# File reading
# ---------------------------------------------------------------------------

@dataclass
class RawTable:
    file: str
    sha256: str
    sheet: str | None
    headers: list[str]
    rows: list[tuple[int, list]]  # (1-based file row number, cells)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_table(path: Path, source: Source, sc: SourceConfig, cfg: RunConfig) -> RawTable:
    path = Path(path)
    if not path.is_file():
        raise IntakeError(f"[{source.value}] File not found: {path.name}")
    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > cfg.max_file_mb:
        raise IntakeError(f"[{source.value}] {path.name} is {size_mb:.1f} MB; the limit is {cfg.max_file_mb} MB (max_file_mb).")
    digest = file_sha256(path)
    suffix = path.suffix.lower()
    if suffix in (".csv", ".txt"):
        headers, rows = _read_csv(path, source, sc, cfg)
        sheet = None
    elif suffix in (".xlsx", ".xlsm"):
        headers, rows, sheet = _read_xlsx(path, source, sc, cfg)
    else:
        raise IntakeError(f"[{source.value}] Unsupported file type {suffix!r}; use CSV or XLSX.")
    return RawTable(path.name, digest, sheet, headers, rows)


def _read_csv(path: Path, source: Source, sc: SourceConfig, cfg: RunConfig):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise IntakeError(
            f"[{source.value}] {path.name} is not valid UTF-8. Re-export it as UTF-8 CSV "
            "(SettleTrail does not guess legacy encodings)."
        ) from None
    if "\x00" in text:
        raise IntakeError(f"[{source.value}] {path.name} contains NUL bytes; it does not look like a CSV file.")
    if not text.strip():
        raise IntakeError(f"[{source.value}] {path.name} is empty.")
    csv.field_size_limit(max(131072, cfg.max_file_mb * 1024 * 1024))
    delimiter = sc.delimiter
    if delimiter is None:
        first = text.splitlines()[0] if text else ""
        counts = {d: first.count(d) for d in (",", ";", "\t", "|")}
        best = max(counts.values())
        winners = [d for d, c in counts.items() if c == best and c > 0]
        if len(winners) != 1:
            raise ClarificationRequired(source, "delimiter", f"Cannot determine the column delimiter of {path.name}.", [",", ";", "\\t", "|"])
        delimiter = winners[0]
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = []
    headers: list[str] | None = None
    try:
        iterator = list(enumerate(reader, start=1))
    except csv.Error as exc:
        raise IntakeError(f"[{source.value}] {path.name} is not a readable CSV file: {exc}") from None
    for i, cells in iterator:
        if headers is None:
            headers = cells
            continue
        if not any(c.strip() for c in cells):
            continue
        if len(rows) >= cfg.max_rows:
            raise IntakeError(f"[{source.value}] {path.name} exceeds max_rows={cfg.max_rows}.")
        rows.append((i, cells))
    if headers is None:
        raise IntakeError(f"[{source.value}] {path.name} is empty.")
    return headers, rows


def _read_xlsx(path: Path, source: Source, sc: SourceConfig, cfg: RunConfig):
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover
        raise IntakeError("openpyxl is required for XLSX input.") from exc
    try:
        # data_only: read cached cell values; formulas are never evaluated by SettleTrail.
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise IntakeError(f"[{source.value}] Cannot open {path.name} as XLSX: {type(exc).__name__}") from exc
    try:
        names = wb.sheetnames
        if sc.sheet:
            if sc.sheet not in names:
                raise IntakeError(f"[{source.value}] Worksheet {sc.sheet!r} not found in {path.name}; available: {names}")
            sheet = sc.sheet
        elif len(names) == 1:
            sheet = names[0]
        else:
            raise ClarificationRequired(source, "sheet", f"{path.name} has several worksheets; choose one.", names)
        ws = wb[sheet]
        if not hasattr(ws, "iter_rows"):
            raise IntakeError(f"[{source.value}] Sheet {sheet!r} in {path.name} is a chart, not a worksheet.")
        headers = None
        rows = []
        for i, cells in enumerate(ws.iter_rows(values_only=True), start=1):
            cells = ["" if c is None else c for c in cells]
            if headers is None:
                if not any(str(c).strip() for c in cells):
                    continue
                headers = [str(c) for c in cells]
                continue
            if not any(str(c).strip() for c in cells):
                continue
            if len(rows) >= cfg.max_rows:
                raise IntakeError(f"[{source.value}] {path.name} exceeds max_rows={cfg.max_rows}.")
            rows.append((i, list(cells)))
        if headers is None:
            raise IntakeError(f"[{source.value}] Worksheet {sheet!r} in {path.name} is empty.")
        return headers, rows, sheet
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------

def map_columns(headers: list[str], source: Source, sc: SourceConfig) -> dict[str, int]:
    norm = [normalise_header(h) for h in headers]
    mapping: dict[str, int] = {}
    allowed = FIELDS_BY_SOURCE[source]
    for fieldname, header in sc.columns.items():
        if fieldname not in allowed:
            raise IntakeError(f"[{source.value}] Unknown field {fieldname!r} in column mapping; allowed: {list(allowed)}")
        target = normalise_header(header)
        hits = [i for i, h in enumerate(norm) if h == target]
        if not hits:
            raise IntakeError(f"[{source.value}] Mapped column {header!r} for {fieldname} not found. Headers: {headers}")
        if len(hits) > 1:
            raise ClarificationRequired(source, fieldname, f"Header {header!r} appears more than once.", [str(i) for i in hits])
        mapping[fieldname] = hits[0]
    for fieldname in allowed:
        if fieldname in mapping:
            continue
        hits = [i for i, h in enumerate(norm) if h in ALIASES[fieldname] and i not in mapping.values()]
        if len(hits) > 1:
            raise ClarificationRequired(
                source, fieldname,
                f"Several columns could be {fieldname}: {[headers[i] for i in hits]}. Map one explicitly.",
                [headers[i] for i in hits],
            )
        if hits:
            mapping[fieldname] = hits[0]
    missing = [f for f in REQUIRED[source] if f not in mapping]
    if source is Source.BANK and "gross" not in mapping and not ("credit" in mapping or "debit" in mapping):
        missing.append("gross (or credit/debit)")
    if missing:
        raise IntakeError(
            f"[{source.value}] Required columns not found: {missing}. Headers present: {headers}. "
            "Add a [sources.%s.columns] mapping." % source.value
        )
    if "currency" not in mapping and not sc.currency:
        raise ClarificationRequired(
            source, "currency",
            "The file has no currency column. Set sources.%s.currency explicitly (SettleTrail does not assume a currency)." % source.value,
        )
    return mapping


def _cell(cells: list, idx: int | None):
    if idx is None or idx >= len(cells):
        return None
    v = cells[idx]
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def _text(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = unicodedata.normalize("NFKC", str(v)).strip()
    return s or None


# ---------------------------------------------------------------------------
# Loading a source
# ---------------------------------------------------------------------------

def load_source(path: Path, source: Source, cfg: RunConfig, table: money.CurrencyTable) -> LoadedSource:
    sc = cfg.source(source)
    raw = read_table(Path(path), source, sc, cfg)
    mapping = map_columns(raw.headers, source, sc)
    loaded = LoadedSource(source, raw.file, raw.sha256, len(raw.rows))
    issues = loaded.issues
    type_labels = dict(DEFAULT_TYPE_LABELS)
    type_labels.update({normalise_label(k): v for k, v in sc.event_types.items()})
    allowed_types = EVENT_TYPES_BY_SOURCE[source]

    # Column-level separator and date-format inference -------------------------
    conventions: dict[str, str | None] = {}
    for f in AMOUNT_FIELDS:
        if f not in mapping:
            continue
        if sc.decimal_separator != "auto":
            conventions[f] = money.DOT_DECIMAL if sc.decimal_separator == "." else money.COMMA_DECIMAL
            continue
        common = set(money.CONVENTIONS)
        ambiguous_example = None
        for _, cells in raw.rows:
            v = _cell(cells, mapping[f])
            if v is None or not isinstance(v, str):
                continue
            try:
                cands = money.candidate_conventions(v)
            except money.AmountError:
                continue  # reported per row later
            if len(cands) == 2:
                try:
                    money.parse_amount(v)
                except money.AmountError:
                    ambiguous_example = v
            elif cands:
                common &= cands
        if not common:
            raise ClarificationRequired(source, f, "The column mixes '.'-decimal and ','-decimal amounts. Set decimal_separator.", [".", ","])
        if len(common) == 1:
            conventions[f] = common.pop()
        elif ambiguous_example is not None:
            raise ClarificationRequired(
                source, f,
                f"Amounts such as {ambiguous_example!r} are ambiguous (thousands or decimal separator). Set decimal_separator.",
                [".", ","],
            )
        else:
            conventions[f] = None
    date_formats: dict[str, str | None] = {}
    for f in DATE_FIELDS:
        if f not in mapping:
            continue
        values = [_cell(c, mapping[f]) for _, c in raw.rows]
        values = [v for v in values if v is not None]
        try:
            date_formats[f] = dates_mod.infer_format(values, sc.date_format)
        except dates_mod.DateAmbiguity as exc:
            raise ClarificationRequired(source, f, str(exc), exc.candidates) from None
        except dates_mod.DateError as exc:
            raise ClarificationRequired(
                source, f, f"{exc} Some values in this column do not fit any single date format; set date_format "
                f"for the {source.value} source (invalid rows will then be reported individually).",
                list(dates_mod.CANDIDATE_FORMATS)) from None

    # First pass: parse raw values --------------------------------------------
    parsed_rows = []
    for row_no, cells in raw.rows:
        rec: dict = {"_row": row_no, "_errors": []}

        def err(code, msg, fieldname=None):
            rec["_errors"].append(Issue("error", code, source.value, msg, row_no, fieldname))

        extra = [c for c in cells[len(raw.headers):] if str(c).strip()]
        if extra:
            err("ragged_row", f"Row has {len(cells)} cells but the header has {len(raw.headers)}; the extra values "
                f"({', '.join(repr(str(c)) for c in extra[:3])}) suggest an unquoted separator inside a value. "
                "The row is excluded rather than guessed.")
        for f in FIELDS_BY_SOURCE[source]:
            rec[f] = _cell(cells, mapping.get(f))
        # currency
        cur_raw = rec.get("currency") or sc.currency
        try:
            rec["currency"] = money.normalise_currency(cur_raw)
            table.exponent(rec["currency"])
        except money.AmountError as exc:
            err("invalid_currency", str(exc), "currency")
        # amounts
        for f in AMOUNT_FIELDS:
            if f in mapping and rec.get(f) is not None:
                try:
                    rec[f] = money.parse_amount(rec[f], conventions.get(f))
                except money.AmountError as exc:
                    err("unparseable_amount", f"{f}: {exc}", f)
                    rec[f] = None
        # dates
        for f in DATE_FIELDS:
            if f in mapping and rec.get(f) is not None:
                fmt = date_formats.get(f)
                try:
                    rec[f] = dates_mod.parse_with(rec[f], fmt) if fmt or isinstance(rec[f], (dt.date, dt.datetime)) else _strict_iso(rec[f])
                except dates_mod.DateError as exc:
                    err("invalid_date", str(exc), f)
                    rec[f] = None
        if rec.get("transaction_date") is None and not any(e.field == "transaction_date" for e in rec["_errors"]):
            err("missing_date", "Transaction date is missing.", "transaction_date")
        # event type
        if source is Source.BANK:
            amount = _bank_amount(rec, mapping, err)
            rec["gross"] = amount
            rec["event_type"] = None if amount is None else ("bank_credit" if amount >= 0 else "bank_debit")
        else:
            label = rec.get("event_type")
            canon = type_labels.get(normalise_label(label)) if label is not None else None
            if label is None:
                err("missing_event_type", "Event type is missing.", "event_type")
            elif normalise_label(label) in NON_SETTLING_TYPES:
                rec["_errors"].append(Issue("info", "non_settling_event", source.value,
                                            f"Event type {label!r} does not move settled funds; excluded.", row_no, "event_type"))
                rec["_excluded_info"] = True
            elif canon is None or canon not in allowed_types:
                err("unknown_event_type", f"Event type {label!r} is not recognised for the {source.value} source. "
                    "Map it under event_types in the configuration.", "event_type")
            rec["event_type"] = canon
            if rec.get("gross") is None and not any(e.field == "gross" for e in rec["_errors"]) and raw.sheet:
                err("missing_amount", "Amount is missing (in XLSX files this also happens when a formula cell has no "
                    "saved value: open and save the file in Excel, or export values).", "gross")
            elif rec.get("gross") is None and not any(e.field == "gross" for e in rec["_errors"]):
                err("missing_amount", "Amount is missing.", "gross")
        parsed_rows.append(rec)

    # Sign convention (whole source) -------------------------------------------
    sign_mode = _resolve_sign_convention(source, sc, parsed_rows, allowed_types)
    fee_mode = _resolve_fee_sign(source, sc, parsed_rows) if source is Source.PROVIDER else None
    loaded.resolved_settings = {
        "mapping": {f: raw.headers[i] for f, i in sorted(mapping.items())},
        "decimal_conventions": conventions,
        "date_formats": date_formats,
        "sign_convention": sign_mode,
        "fee_sign": fee_mode,
        "sheet": raw.sheet,
    }

    # Second pass: build events ------------------------------------------------
    for rec in parsed_rows:
        row_no = rec["_row"]
        event_id = f"{source.prefix}-{row_no:06d}"
        errors = [e for e in rec["_errors"] if e.severity == "error"]
        infos = [e for e in rec["_errors"] if e.severity != "error"]
        for e in rec["_errors"]:
            issues.append(Issue(e.severity, e.code, e.source, e.message, e.row, e.field, event_id))
        if errors or rec.get("_excluded_info"):
            loaded.excluded_rows.append(row_no)
            continue
        etype = rec["event_type"]
        expected = allowed_types[etype]
        gross = rec["gross"]
        if source is not Source.BANK:
            if sign_mode == "absolute":
                if expected is None:
                    issues.append(Issue("error", "sign_unknown", source.value,
                                        f"{etype} rows need signed amounts; the source uses absolute amounts.", row_no, "gross", event_id))
                    loaded.excluded_rows.append(row_no)
                    continue
                if gross < 0:
                    issues.append(Issue("error", "incorrect_sign", source.value,
                                        f"Negative amount in a source with absolute amounts ({etype}).", row_no, "gross", event_id))
                    loaded.excluded_rows.append(row_no)
                    continue
                gross = gross * expected
            elif expected is not None and gross != 0 and (gross > 0) != (expected > 0):
                issues.append(Issue("error", "incorrect_sign", source.value,
                                    f"{etype} amount {gross} has the wrong sign for this event type.", row_no, "gross", event_id))
                loaded.excluded_rows.append(row_no)
                continue
        currency = rec["currency"]
        derived: list[str] = []
        try:
            gross_minor = money.to_minor(gross, currency, table)
            fee_minor = net_minor = None
            if source is Source.PROVIDER:
                fee_minor, net_minor, derived = _provider_fee_net(rec, gross, fee_mode, expected, sign_mode, currency, table)
            recorded_fee = rec.get("recorded_fee")
            if source is Source.INTERNAL and recorded_fee is not None:
                # The recorded fee is a magnitude signed by event type: a cost on sales and chargebacks,
                # a fee returned to the merchant on refunds (as providers report it).
                mag = abs(money.to_minor(recorded_fee, currency, table))
                fee_minor = mag if etype == "refund" else -mag
        except money.AmountError as exc:
            issues.append(Issue("error", "amount_precision", source.value, str(exc), row_no, "gross", event_id))
            loaded.excluded_rows.append(row_no)
            continue
        except _ConflictingAmounts as exc:
            issues.append(Issue("error", "conflicting_amounts", source.value, str(exc), row_no, "net", event_id))
            loaded.excluded_rows.append(row_no)
            continue
        refs = {k: _text(rec.get(k)) for k in ("source_record_id", "transaction_ref", "order_ref", "original_ref",
                                                 "batch_ref", "payout_ref", "merchant_id", "account_id", "description")}
        if source is not Source.BANK and etype in ("sale", "refund", "chargeback") and not (refs["transaction_ref"] or refs["order_ref"]):
            issues.append(Issue("warning", "missing_identifier", source.value,
                                "Row has neither a transaction nor an order reference; it can only be matched as a review candidate.",
                                row_no, None, event_id))
        if source is Source.PROVIDER and etype not in ("payout", "payout_failure") and not refs["batch_ref"]:
            issues.append(Issue("warning", "missing_batch", source.value,
                                "Provider event has no settlement batch reference; it cannot be tied to a payout.", row_no, "batch_ref", event_id))
        loaded.events.append(Event(
            event_id=event_id, source=source, event_type=etype, currency=currency,
            gross_minor=gross_minor, fee_minor=fee_minor, net_minor=net_minor,
            provenance=Provenance(raw.file, raw.sha256, raw.sheet, row_no),
            transaction_date=rec.get("transaction_date"), value_date=rec.get("value_date"),
            settlement_date=rec.get("settlement_date"), derived_fields=tuple(derived), **refs,
        ))
    return loaded


def _strict_iso(value) -> dt.date:
    return dates_mod.parse_with(value, "%Y-%m-%d")


def _bank_amount(rec, mapping, err):
    if "gross" in mapping:
        if rec.get("gross") is None:
            err("missing_amount", "Amount is missing.", "gross")
        return rec.get("gross")
    credit, debit = rec.get("credit"), rec.get("debit")
    if credit is not None and debit is not None and credit != 0 and debit != 0:
        err("conflicting_amounts", "Row has both a credit and a debit amount.", "credit")
        return None
    if credit is not None and credit != 0:
        return abs(credit)
    if debit is not None and debit != 0:
        return -abs(debit)
    if credit is None and debit is None:
        err("missing_amount", "Row has no credit or debit amount.", "credit")
        return None
    return Decimal(0)


class _ConflictingAmounts(ValueError):
    pass


def _resolve_sign_convention(source, sc, rows, allowed) -> str:
    if source is Source.BANK:
        return "signed"
    if sc.sign_convention != "auto":
        return sc.sign_convention
    neg_types = [r for r in rows if r.get("event_type") and allowed.get(r["event_type"]) == -1
                 and r.get("gross") is not None and r["gross"] != 0]
    if not neg_types:
        return "signed"  # only positive-type events: both conventions give the same result
    if any(r["gross"] < 0 for r in neg_types):
        return "signed"
    if any(allowed.get(r.get("event_type")) is None for r in rows if r.get("event_type")):
        raise ClarificationRequired(
            source, "sign_convention",
            "Refund/fee-type amounts are all positive, but the file also contains adjustments whose sign cannot be "
            "derived from the type. Confirm sign_convention (signed or absolute).", ["signed", "absolute"])
    return "absolute"


def _resolve_fee_sign(source, sc, rows) -> str:
    if sc.fee_sign != "auto":
        return sc.fee_sign
    with_fee = [r for r in rows if r.get("fee") not in (None, 0) and r.get("gross") is not None]
    if not with_fee:
        return "signed"  # no non-zero fees; nothing to decide
    if any(r["fee"] < 0 for r in with_fee):
        return "signed"
    with_net = [r for r in with_fee if r.get("net") is not None]
    if with_net:
        # gross - fee == net (in absolute terms) means fees are shown as positive deductions.
        # Decide only if every row that fits one reading fits the same one. Rows that fit neither
        # are reported later as conflicting_amounts; they do not decide the convention.
        deduct = sum(abs(r["gross"]) - r["fee"] == abs(r["net"]) for r in with_net)
        signed = sum(abs(r["gross"]) + r["fee"] == abs(r["net"]) for r in with_net)
        if deduct and not signed:
            return "positive_deduction"
        if signed and not deduct:
            return "signed"
    raise ClarificationRequired(
        source, "fee_sign",
        "Fees are all positive and the net column does not settle whether they are deductions. "
        "Set fee_sign to positive_deduction (net = gross - fee) or signed (net = gross + fee).",
        ["positive_deduction", "signed"])


def _provider_fee_net(rec, gross, fee_mode, expected, sign_mode, currency, table):
    """Return (fee_minor, net_minor, derived_fields) with net == gross + fee enforced."""
    derived = []
    fee = rec.get("fee")
    net = rec.get("net")
    if fee is not None:
        fee = -abs(fee) if fee_mode == "positive_deduction" else fee
    if net is not None and sign_mode == "absolute" and expected is not None:
        net = abs(net) * expected
    gross_m = money.to_minor(gross, currency, table)
    fee_m = money.to_minor(fee, currency, table) if fee is not None else None
    net_m = money.to_minor(net, currency, table) if net is not None else None
    if fee_m is None and net_m is None:
        return None, None, derived
    if fee_m is None:
        fee_m = net_m - gross_m
        derived.append("fee")
    elif net_m is None:
        net_m = gross_m + fee_m
        derived.append("net")
    elif gross_m + fee_m != net_m:
        raise _ConflictingAmounts(
            f"gross {gross_m} + fee {fee_m} != net {net_m} (minor units); the row is internally inconsistent.")
    return fee_m, net_m, derived
