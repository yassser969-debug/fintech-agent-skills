"""Monetary representation and strict amount parsing.

All authoritative amounts are integers in the currency's minor unit (e.g. halalas
for SAR, cents for EUR, fils for KWD). Parsing goes through ``decimal.Decimal``;
binary floating point is never used for money.

Parsing never rounds. A value with more decimal places than the currency allows
is rejected, because rounding it would change the financial result silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

# Minor-unit exponents from ISO 4217 List One (maintained by SIX Financial
# Information AG). This is a curated subset; add others through configuration
# (``[currencies]`` table) rather than editing code.
ISO_4217_MINOR_UNITS: dict[str, int] = {
    # Gulf and wider MENA
    "SAR": 2, "AED": 2, "QAR": 2, "EGP": 2, "MAD": 2,
    "KWD": 3, "BHD": 3, "OMR": 3, "JOD": 3, "TND": 3, "LYD": 3, "IQD": 3,
    # Europe
    "EUR": 2, "GBP": 2, "CHF": 2, "SEK": 2, "NOK": 2, "DKK": 2, "PLN": 2,
    "CZK": 2, "HUF": 2, "RON": 2, "TRY": 2, "ISK": 0,
    # Americas / Asia-Pacific / other
    "USD": 2, "CAD": 2, "MXN": 2, "BRL": 2, "CLP": 0,
    "JPY": 0, "KRW": 0, "CNY": 2, "HKD": 2, "SGD": 2, "INR": 2,
    "AUD": 2, "NZD": 2, "ZAR": 2,
}

ARABIC_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)
ARABIC_DECIMAL_SEPARATOR = "٫"   # ٫
ARABIC_THOUSANDS_SEPARATOR = "٬"  # ٬

DOT_DECIMAL = "dot"      # 1,234.56
COMMA_DECIMAL = "comma"  # 1.234,56
CONVENTIONS = (DOT_DECIMAL, COMMA_DECIMAL)

_SPACES = re.compile(r"[\s  ']")  # spaces, NBSP, narrow NBSP, apostrophe (Swiss)


class AmountError(ValueError):
    """An amount could not be parsed without guessing."""


@dataclass(frozen=True)
class CurrencyTable:
    minor_units: dict[str, int]

    @classmethod
    def default(cls, overrides: dict[str, int] | None = None) -> "CurrencyTable":
        table = dict(ISO_4217_MINOR_UNITS)
        for code, exp in (overrides or {}).items():
            code = str(code).upper()
            if not re.fullmatch(r"[A-Z]{3}", code) or not isinstance(exp, int) or not 0 <= exp <= 4:
                raise ValueError(f"Invalid currency override {code!r}: {exp!r}")
            table[code] = exp
        return cls(table)

    def exponent(self, currency: str) -> int:
        try:
            return self.minor_units[currency]
        except KeyError:
            raise AmountError(
                f"Currency {currency!r} is not in the minor-unit table. "
                "Add it under [currencies] in the configuration with its ISO 4217 minor unit."
            ) from None

    def is_known(self, currency: str) -> bool:
        return currency in self.minor_units


def normalise_currency(raw) -> str:
    code = str(raw or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", code):
        raise AmountError(f"Invalid currency code {raw!r}; expected a 3-letter ISO 4217 code.")
    return code


def _prepare(text: str) -> tuple[str, bool]:
    """Normalise digits and detect negative notation. Returns (unsigned text, negative)."""
    s = str(text).translate(ARABIC_DIGITS)
    s = s.replace(ARABIC_DECIMAL_SEPARATOR, "\x00D").replace(ARABIC_THOUSANDS_SEPARATOR, "")
    s = _SPACES.sub("", s)
    s = s.replace("−", "-")  # unicode minus
    if not s:
        raise AmountError("Amount is empty.")
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    if s.startswith("-"):
        if negative:
            raise AmountError(f"Amount {text!r} has more than one negative marker.")
        negative, s = True, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if s.endswith("-"):
        if negative:
            raise AmountError(f"Amount {text!r} has more than one negative marker.")
        negative, s = True, s[:-1]
    if not s or not re.fullmatch(r"[0-9.,\x00D]+", s):
        raise AmountError(f"Amount {text!r} contains characters other than digits and separators.")
    return s, negative


def candidate_conventions(text: str) -> set[str]:
    """Return the separator conventions under which ``text`` is a valid amount."""
    s, _ = _prepare(text)
    if "\x00D" in s:
        return set(CONVENTIONS)  # explicit Arabic decimal separator: unambiguous
    result = set()
    for conv in CONVENTIONS:
        try:
            _to_decimal(s, conv)
            result.add(conv)
        except AmountError:
            pass
    return result


def _to_decimal(s: str, convention: str) -> Decimal:
    if "\x00D" in s:
        if "," in s or "." in s.replace("\x00D", ""):
            raise AmountError("Mixed Arabic and Latin separators.")
        s = s.replace("\x00D", ".")
        return Decimal(s)
    dec, thou = (".", ",") if convention == DOT_DECIMAL else (",", ".")
    if s.count(dec) > 1:
        raise AmountError("More than one decimal separator.")
    int_part, _, frac = s.partition(dec)
    if thou in frac:
        raise AmountError("Thousands separator after the decimal separator.")
    if thou in int_part:
        groups = int_part.split(thou)
        if not groups[0] or len(groups[0]) > 3 or any(len(g) != 3 for g in groups[1:]):
            raise AmountError("Thousands separators are not in groups of three.")
        int_part = "".join(groups)
    if not int_part and not frac:
        raise AmountError("No digits.")
    return Decimal(f"{int_part or '0'}.{frac or '0'}")


def parse_amount(text, convention: str | None = None) -> Decimal:
    """Parse ``text`` to a Decimal.

    ``convention`` must be given when the value is ambiguous (e.g. ``1,234`` could be
    1234 or 1.234). Numbers that are already numeric (int/Decimal from a spreadsheet)
    are accepted directly; floats are converted through ``repr`` to avoid binary noise.
    """
    if isinstance(text, bool):
        raise AmountError("Boolean is not an amount.")
    if isinstance(text, int):
        return Decimal(text)
    if isinstance(text, Decimal):
        return text
    if isinstance(text, float):
        # Spreadsheet numeric cells arrive as floats; repr gives the shortest
        # round-tripping decimal string (e.g. 0.1 -> '0.1').
        if text != text or text in (float("inf"), float("-inf")):
            raise AmountError("Amount is not a finite number.")
        return Decimal(repr(text))
    s, negative = _prepare(text)
    convs = candidate_conventions(text)
    if not convs:
        raise AmountError(f"Amount {text!r} is not a valid number under either separator convention.")
    if convention is None:
        values = {_to_decimal(s, c) for c in convs}
        if len(values) > 1:
            raise AmountError(
                f"Amount {text!r} is ambiguous: it means {sorted(values)} depending on whether "
                "',' or '.' is the decimal separator. Set decimal_separator for this source."
            )
        value = values.pop()
    else:
        if convention not in convs:
            raise AmountError(f"Amount {text!r} is not valid with the {convention}-decimal convention.")
        value = _to_decimal(s, convention)
    return -value if negative else value


def to_minor(value: Decimal, currency: str, table: CurrencyTable) -> int:
    """Convert a Decimal amount to integer minor units without rounding."""
    exp = table.exponent(currency)
    if not value.is_finite() or value.adjusted() >= 15:
        raise AmountError(f"Amount {value} is outside the supported range (below 10^15).")
    with localcontext() as ctx:
        ctx.prec = 60
        scaled = value.scaleb(exp)
    if scaled != scaled.to_integral_value():
        raise AmountError(
            f"Amount {value} has more decimal places than {currency} allows ({exp}); "
            "it was not rounded."
        )
    try:
        return int(scaled)
    except (InvalidOperation, ValueError) as exc:
        raise AmountError(f"Amount {value} cannot be represented.") from exc


def format_minor(minor: int, currency: str, table: CurrencyTable) -> str:
    """Human-readable amount, e.g. ``-1,234.50 SAR``."""
    exp = table.exponent(currency)
    value = Decimal(minor).scaleb(-exp)
    return f"{value:,.{exp}f} {currency}"


def minor_to_decimal(minor: int, currency: str, table: CurrencyTable) -> Decimal:
    exp = table.exponent(currency)
    return Decimal(minor).scaleb(-exp).quantize(Decimal(1).scaleb(-exp))
