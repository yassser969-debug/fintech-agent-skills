import datetime as dt

import pytest

from settletrail import dates


def test_unambiguous_day_first():
    assert dates.infer_format(["13/03/2026", "01/03/2026"]) == "%d/%m/%Y"


def test_ambiguous_column_raises():
    with pytest.raises(dates.DateAmbiguity) as exc:
        dates.infer_format(["01/03/2026", "02/03/2026"])
    assert "%d/%m/%Y" in exc.value.candidates and "%m/%d/%Y" in exc.value.candidates


def test_configured_format_wins():
    assert dates.infer_format(["01/03/2026"], "%d/%m/%Y") == "%d/%m/%Y"


def test_iso_datetime_truncated_without_timezone_shift():
    assert dates.parse_with("2026-03-01T23:30:00+03:00", dates.infer_format(["2026-03-01T23:30:00+03:00"])) == dt.date(2026, 3, 1)


def test_invalid_calendar_date_rejected():
    with pytest.raises(dates.DateError):
        dates.parse_with("2026-02-30", "%Y-%m-%d")
