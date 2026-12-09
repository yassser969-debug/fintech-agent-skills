"""Strict date parsing with column-level ambiguity detection.

A date such as ``03/04/2026`` means 3 April or 4 March depending on the export.
SettleTrail never picks one silently: the format is inferred for a whole column
only when exactly one candidate format reads every value, or when all remaining
candidates give identical dates. Otherwise the user must set ``date_format``.
"""

from __future__ import annotations

import datetime as dt
import re

from .money import ARABIC_DIGITS

CANDIDATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d.%m.%Y",
    "%d-%m-%Y",
    "%m-%d-%Y",
)

_ISO_DATETIME = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")


class DateError(ValueError):
    pass


class DateAmbiguity(DateError):
    def __init__(self, message: str, candidates: list[str], examples: list[str]):
        super().__init__(message)
        self.candidates = candidates
        self.examples = examples


def _clean(value) -> str:
    s = str(value).strip().translate(ARABIC_DIGITS)
    m = _ISO_DATETIME.match(s)
    if m:
        # Date part as reported. Time zones are NOT converted (documented limitation).
        return m.group(1)
    return s


def parse_with(value, fmt: str) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.datetime.strptime(_clean(value), fmt).date()
    except ValueError as exc:
        raise DateError(f"Date {value!r} does not match format {fmt!r}.") from exc


def infer_format(values: list, configured: str | None = None) -> str | None:
    """Return the format to use for a column, or raise DateAmbiguity / DateError.

    Returns None when every value is already a date object (e.g. from XLSX).
    """
    texts = [v for v in values if not isinstance(v, (dt.date, dt.datetime)) and str(v).strip()]
    if configured:
        return configured
    if not texts:
        return None
    candidates = []
    for fmt in CANDIDATE_FORMATS:
        try:
            for v in texts:
                dt.datetime.strptime(_clean(v), fmt)
            candidates.append(fmt)
        except ValueError:
            continue
    if not candidates:
        raise DateError(f"No supported date format reads all values (e.g. {texts[0]!r}). Set date_format.")
    if len(candidates) == 1:
        return candidates[0]
    # Several formats read every value: acceptable only if they agree on every date.
    for v in texts:
        parsed = {dt.datetime.strptime(_clean(v), f).date() for f in candidates}
        if len(parsed) > 1:
            raise DateAmbiguity(
                f"Dates such as {v!r} are ambiguous (candidate formats: {', '.join(candidates)}). "
                "Set date_format for this source.",
                candidates,
                [str(x) for x in texts[:3]],
            )
    return candidates[0]
