"""Intake: header mapping, Arabic input, ambiguity handling and malformed files."""
import pytest
from openpyxl import Workbook

from conftest import write_csv
from settletrail import intake, money
from settletrail.config import RunConfig, apply_config
from settletrail.model import Source

T = money.CurrencyTable.default()


def load(path, source=Source.INTERNAL, config=None):
    return intake.load_source(path, source, apply_config(RunConfig(), config or {}), T)


def test_arabic_headers_digits_and_type_labels(tmp_path):
    p = write_csv(tmp_path / "i.csv", ["رقم الطلب", "رقم العملية", "نوع العملية", "المبلغ", "العملة", "التاريخ"],
                  [["ط-١", "TX1", "بيع", "١٬٢٣٤٫٥٠", "SAR", "٢٠٢٦-٠٣-٠١"],
                   ["ط-٢", "TX2", "استرداد", "-٣٥٠", "SAR", "٢٠٢٦-٠٣-٠٢"]])
    l = load(p)
    assert [(e.event_type, e.gross_minor, e.date.isoformat()) for e in l.events] == [
        ("sale", 123450, "2026-03-01"), ("refund", -35000, "2026-03-02")]
    assert l.events[0].order_ref == "ط-١"


def test_semicolon_and_comma_decimal(tmp_path):
    p = write_csv(tmp_path / "i.csv", ["order_id", "type", "amount", "currency", "date"],
                  [["A", "sale", "1.234,50", "EUR", "13.03.2026"], ["B", "sale", "10,05", "EUR", "14.03.2026"]], delimiter=";")
    l = load(p)
    assert [e.gross_minor for e in l.events] == [123450, 1005]


def test_ambiguous_amount_column_stops(tmp_path):
    p = write_csv(tmp_path / "i.csv", ["order_id", "type", "amount", "currency", "date"],
                  [["A", "sale", "1,234", "USD", "2026-03-01"]])
    with pytest.raises(intake.ClarificationRequired) as exc:
        load(p)
    assert exc.value.field == "gross"
    assert load(p, config={"sources": {"internal": {"decimal_separator": "."}}}).events[0].gross_minor == 123400


def test_ambiguous_date_order_stops(tmp_path):
    p = write_csv(tmp_path / "i.csv", ["order_id", "type", "amount", "currency", "date"],
                  [["A", "sale", "1.00", "USD", "01/03/2026"], ["B", "sale", "1.00", "USD", "02/03/2026"]])
    with pytest.raises(intake.ClarificationRequired) as exc:
        load(p)
    assert exc.value.field == "transaction_date"
    l = load(p, config={"sources": {"internal": {"date_format": "%m/%d/%Y"}}})
    assert l.events[0].date.isoformat() == "2026-01-03"


def test_absolute_refunds_need_sign_decision_only_when_unclear(tmp_path):
    # All amounts positive and a refund present: absolute convention, refund sign applied from its type
    p = write_csv(tmp_path / "i.csv", ["order_id", "type", "amount", "currency", "date"],
                  [["A", "sale", "10.00", "SAR", "2026-03-01"], ["A", "refund", "4.00", "SAR", "2026-03-02"]])
    l = load(p)
    assert [e.gross_minor for e in l.events] == [1000, -400]
    assert l.resolved_settings["sign_convention"] == "absolute"


def test_row_errors_exclude_only_that_row(tmp_path):
    p = write_csv(tmp_path / "i.csv", ["order_id", "type", "amount", "currency", "date"],
                  [["A", "sale", "10.00", "SAR", "2026-03-01"], ["B", "sale", "ten", "SAR", "2026-03-01"],
                   ["C", "sale", "5.00", "SAQ", "2026-03-01"], ["D", "sale", "5.001", "SAR", "2026-03-01"],
                   ["E", "sale", "5.00", "SAR", "2026-02-30"], ["F", "authorisation", "5.00", "SAR", "2026-03-01"],
                   ["G", "teleport", "5.00", "SAR", "2026-03-01"]])
    l = load(p)
    assert [e.order_ref for e in l.events] == ["A"]
    codes = {(i.row, i.code) for i in l.issues}
    assert {(3, "unparseable_amount"), (4, "invalid_currency"), (5, "amount_precision"), (6, "invalid_date"),
            (7, "non_settling_event"), (8, "unknown_event_type")} <= codes
    assert len(l.excluded_rows) == 6


def test_missing_required_column(tmp_path):
    p = write_csv(tmp_path / "i.csv", ["order_id", "amount", "currency", "date"], [["A", "1.00", "SAR", "2026-03-01"]])
    with pytest.raises(intake.IntakeError):
        load(p)


def test_provider_fee_net_consistency(tmp_path):
    h = ["id", "type", "gross", "fee", "net", "currency", "date"]
    p = write_csv(tmp_path / "p.csv", h, [["1", "sale", "100.00", "2.50", "97.50", "SAR", "2026-03-01"],
                                          ["2", "sale", "100.00", "2.50", "99.00", "SAR", "2026-03-01"]])
    l = load(p, Source.PROVIDER)
    assert [(e.fee_minor, e.net_minor) for e in l.events] == [(-250, 9750)]
    assert any(i.code == "conflicting_amounts" and i.row == 3 for i in l.issues)


def test_non_utf8_rejected(tmp_path):
    p = tmp_path / "i.csv"
    p.write_bytes("order,type,amount,currency,date\nA,sale,1.00,SAR,2026-03-01\né,sale,1,SAR,2026-03-01\n".encode("latin-1"))
    with pytest.raises(intake.IntakeError, match="UTF-8"):
        load(p)


def test_nul_bytes_rejected(tmp_path):
    p = tmp_path / "i.csv"
    p.write_bytes(b"order,type,amount,currency,date\nA,sale,1\x00,SAR,2026-03-01\n")
    with pytest.raises(intake.IntakeError):
        load(p)


def test_size_and_row_limits(tmp_path):
    rows = [[f"O{i}", "sale", "1.00", "SAR", "2026-03-01"] for i in range(20)]
    p = write_csv(tmp_path / "i.csv", ["order_id", "type", "amount", "currency", "date"], rows)
    with pytest.raises(intake.IntakeError):
        load(p, config={"run": {"max_rows": 10}})


def test_unsupported_extension(tmp_path):
    p = tmp_path / "i.json"
    p.write_text("{}")
    with pytest.raises(intake.IntakeError):
        load(p)


def test_xlsx_multiple_sheets_requires_choice(tmp_path):
    wb = Workbook()
    wb.active.title = "Notes"
    ws = wb.create_sheet("Data")
    ws.append(["order_id", "type", "amount", "currency", "date"])
    ws.append(["A", "sale", 12.5, "SAR", "2026-03-01"])
    p = tmp_path / "i.xlsx"
    wb.save(p)
    with pytest.raises(intake.ClarificationRequired) as exc:
        load(p)
    assert "Data" in exc.value.options
    l = load(p, config={"sources": {"internal": {"sheet": "Data"}}})
    assert l.events[0].gross_minor == 1250 and l.events[0].provenance.sheet == "Data"


def test_provenance_points_to_file_row(tmp_path):
    p = write_csv(tmp_path / "i.csv", ["order_id", "type", "amount", "currency", "date"],
                  [["A", "sale", "1.00", "SAR", "2026-03-01"], ["B", "sale", "2.00", "SAR", "2026-03-01"]])
    e = load(p).events[1]
    assert e.event_id == "INT-000003" and e.provenance.row == 3 and e.provenance.file == "i.csv"
