"""Canonical financial event model (schema version 1).

Sign convention: every amount is signed from the perspective of the balance it
belongs to.

* Internal records: sales are positive, refunds and chargebacks negative.
* Provider (PSP) records: positive increases the merchant's provider balance
  (sale, chargeback reversal, reserve release, payout failure); negative decreases
  it (refund, chargeback, fee, reserve hold, payout).
* Bank records: credits positive, debits negative.

``fee_minor`` is signed the same way, so a processing fee is negative and
``net_minor == gross_minor + fee_minor`` always holds for provider events.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from enum import Enum

SCHEMA_VERSION = "1"


class Source(str, Enum):
    INTERNAL = "internal"
    PROVIDER = "provider"
    BANK = "bank"

    @property
    def prefix(self) -> str:
        return {"internal": "INT", "provider": "PSP", "bank": "BNK"}[self.value]


# Canonical event types and the sign each must carry (None = either sign).
INTERNAL_TYPES = {"sale": +1, "refund": -1, "chargeback": -1}
PROVIDER_TYPES = {
    "sale": +1,
    "refund": -1,
    "chargeback": -1,
    "chargeback_reversal": +1,
    "refund_reversal": +1,
    "fee": -1,
    "adjustment": None,
    "reserve_hold": -1,
    "reserve_release": +1,
    "payout": -1,
    "payout_failure": +1,
}
BANK_TYPES = {"bank_credit": +1, "bank_debit": -1}

# Event types that describe customer transactions and can be matched to internal records.
MATCHABLE_TYPES = ("sale", "refund", "chargeback")
# Provider event types that are not part of a batch's net (they move money out of the balance).
PAYOUT_LAYER_TYPES = ("payout", "payout_failure")
# Records that are recognised but carry no settled money (excluded with an info note).
NON_SETTLING_TYPES = ("authorisation", "authorization", "auth", "pending", "void")

EVENT_TYPES_BY_SOURCE = {
    Source.INTERNAL: INTERNAL_TYPES,
    Source.PROVIDER: PROVIDER_TYPES,
    Source.BANK: BANK_TYPES,
}


@dataclass(frozen=True)
class Provenance:
    file: str            # file name only (no directory) to avoid leaking local paths
    file_sha256: str
    sheet: str | None
    row: int             # 1-based row number in the file, header = row 1

    def ref(self) -> str:
        sheet = f"[{self.sheet}]" if self.sheet else ""
        return f"{self.file}{sheet}:row {self.row}"


@dataclass(frozen=True)
class Event:
    event_id: str
    source: Source
    event_type: str
    currency: str
    gross_minor: int
    provenance: Provenance
    fee_minor: int | None = None
    net_minor: int | None = None
    source_record_id: str | None = None
    transaction_ref: str | None = None
    order_ref: str | None = None
    original_ref: str | None = None
    batch_ref: str | None = None
    payout_ref: str | None = None
    merchant_id: str | None = None
    account_id: str | None = None
    description: str | None = None
    transaction_date: dt.date | None = None
    value_date: dt.date | None = None
    settlement_date: dt.date | None = None
    derived_fields: tuple[str, ...] = ()

    @property
    def amount_minor(self) -> int:
        """Gross for internal/bank; net for provider events (what moves the balance)."""
        if self.source is Source.PROVIDER and self.net_minor is not None:
            return self.net_minor
        return self.gross_minor

    @property
    def date(self) -> dt.date | None:
        return self.transaction_date or self.value_date or self.settlement_date


@dataclass(frozen=True)
class Issue:
    severity: str          # "error" (record excluded), "warning", "info"
    code: str
    source: str
    message: str
    row: int | None = None
    field: str | None = None
    event_id: str | None = None

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("severity", "code", "source", "row", "field", "event_id", "message")}


@dataclass
class LoadedSource:
    source: Source
    file: str
    file_sha256: str
    rows_read: int
    events: list[Event] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    excluded_rows: list[int] = field(default_factory=list)
    resolved_settings: dict = field(default_factory=dict)
