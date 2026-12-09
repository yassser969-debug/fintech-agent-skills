from decimal import Decimal

import pytest
from hypothesis import given, strategies as st

from settletrail import money

T = money.CurrencyTable.default()


@pytest.mark.parametrize("text,conv,expected", [
    ("1,234.56", None, Decimal("1234.56")),
    ("1.234,56", None, Decimal("1234.56")),
    ("(12.50)", None, Decimal("-12.50")),
    ("12.50-", None, Decimal("-12.50")),
    ("-0.01", None, Decimal("-0.01")),
    ("١٬٢٣٤٫٥٦", None, Decimal("1234.56")),     # Arabic-Indic digits and separators
    ("٣٥٠", None, Decimal("350")),
    ("1 234,50", money.COMMA_DECIMAL, Decimal("1234.50")),
    ("1234", None, Decimal("1234")),
])
def test_parse_amount(text, conv, expected):
    assert money.parse_amount(text, conv) == expected


@pytest.mark.parametrize("text", ["1,234", "1.234"])
def test_ambiguous_separator_requires_convention(text):
    with pytest.raises(money.AmountError):
        money.parse_amount(text)


@pytest.mark.parametrize("text", ["--5", "(-5)", "abc", "1,23,4.00", "", "1.2.3"])
def test_rejects_malformed(text):
    with pytest.raises(money.AmountError):
        money.parse_amount(text, money.DOT_DECIMAL)


@pytest.mark.parametrize("value,cur,minor", [
    ("10.50", "SAR", 1050), ("1.234", "KWD", 1234), ("1500", "JPY", 1500), ("0.001", "BHD", 1), ("0", "EUR", 0),
])
def test_to_minor_uses_iso_exponent(value, cur, minor):
    assert money.to_minor(Decimal(value), cur, T) == minor


@pytest.mark.parametrize("value,cur", [("10.505", "SAR"), ("1.5", "JPY"), ("0.0001", "KWD")])
def test_to_minor_never_rounds(value, cur):
    with pytest.raises(money.AmountError):
        money.to_minor(Decimal(value), cur, T)


def test_unknown_currency_is_rejected():
    with pytest.raises(money.AmountError):
        T.exponent("XXQ")


def test_float_input_goes_through_repr_not_binary_value():
    assert money.parse_amount(0.1) == Decimal("0.1")
    assert money.to_minor(money.parse_amount(0.1) + money.parse_amount(0.2), "USD", T) == 30


@given(st.integers(min_value=-10**12, max_value=10**12), st.sampled_from(["SAR", "KWD", "JPY", "EUR"]))
def test_minor_roundtrip(minor, cur):
    text = str(money.minor_to_decimal(minor, cur, T))
    assert money.to_minor(money.parse_amount(text, money.DOT_DECIMAL), cur, T) == minor
