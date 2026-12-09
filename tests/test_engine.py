"""Engine behaviour on small hand-built datasets. Expected figures are worked out by hand in comments."""
from conftest import bridge_lines, categories

I = lambda o, t, typ, amt, d, fee="", cur="SAR": [o, t, typ, amt, cur, d, fee]
P = lambda rid, t, o, orig, typ, g, f, n, d, batch="B1", po="", cur="SAR": [rid, t, o, orig, typ, g, f, n, cur, d, batch, po]
B = lambda d, desc, amt, cur="SAR": [d, desc, amt, cur]


def test_worked_example_bridge(make_run):
    # Internal: 100 + 200 + 50 + 80 + 70 + 70 (duplicate) = 570.00
    # Provider sales 420.00, fees 11.50, refund -30.00 -> payout 378.50; bank 378.50 + 12.00 = 390.50
    out = make_run(
        [I("O1", "T1", "sale", "100.00", "2026-03-01", "2.50"), I("O2", "T2", "sale", "200.00", "2026-03-01", "5.00"),
         I("O3", "T3", "sale", "50.00", "2026-03-02", "1.25"), I("O4", "", "sale", "80.00", "2026-03-30"),
         I("O5", "T5", "sale", "70.00", "2026-03-02"), I("O5", "T5", "sale", "70.00", "2026-03-02")],
        [P("P1", "T1", "O1", "", "sale", "100.00", "2.50", "97.50", "2026-03-01"),
         P("P2", "T2", "O2", "", "sale", "200.00", "6.00", "194.00", "2026-03-01"),
         P("P3", "T3", "O3", "", "sale", "50.00", "1.25", "48.75", "2026-03-02"),
         P("P4", "R1", "O1", "T1", "refund", "-30.00", "0.00", "-30.00", "2026-03-03"),
         P("P5", "T5", "O5", "", "sale", "70.00", "1.75", "68.25", "2026-03-02"),
         P("P6", "", "", "", "payout", "-378.50", "", "", "2026-03-05", "B1", "PO-1")],
        [B("2026-03-06", "PSP SETTLEMENT PO-1", "378.50"), B("2026-03-07", "UNKNOWN CREDIT", "12.00")])
    assert out.result.valid
    br = out.bridge["SAR"]
    assert br["internal_total_minor"] == 57000 and br["bank_total_minor"] == 39050
    assert br["signed_net_difference_minor"] == -17950
    assert bridge_lines(out, "SAR") == {
        ("duplicate_record", "confirmed"): -7000,           # second O5 row removed
        ("settlement_timing", "supported_unconfirmed"): -8000,  # O4 dated on the as-of date
        ("refund_missing_internal", "confirmed"): -3000,
        ("fees_as_recorded", "confirmed"): -875,             # 2.50 + 5.00 + 1.25
        ("fee_difference", "confirmed"): -100,               # 6.00 charged vs 5.00 recorded
        ("provider_fees", "confirmed"): -175,                # O5 has no recorded fee
        ("unmatched_bank_line", "unexplained"): 1200,
    }
    # confirmed explains -7000-3000-875-100-175 = -11150; remaining -6800 = -8000 + 1200
    assert br["confirmed_explained_minor"] == -11150 and br["not_confirmed_minor"] == -6800
    # positive and negative items stay visible even though they partly offset
    m = out.metrics["SAR"]
    assert m["unresolved_gross_exposure_minor"] == 8000 + 1200


def test_equal_amounts_without_reference_are_not_force_matched(make_run):
    out = make_run(
        [I("A", "", "sale", "50.00", "2026-03-01"), I("B", "", "sale", "50.00", "2026-03-01")],
        [P("P1", "", "", "", "sale", "50.00", "0", "50.00", "2026-03-01"),
         P("P2", "", "", "", "sale", "50.00", "0", "50.00", "2026-03-01")],
        [], {"run": {"as_of": "2026-03-20"}})
    assert out.result.matches == []
    assert categories(out).count(("ambiguous_match", "ambiguous")) == 4
    alts = [x.alternatives for x in out.result.exceptions if x.category == "ambiguous_match"]
    assert all(len(a) == 2 for a in alts)   # each record lists both possible counterparts


def test_unique_amount_candidate_is_supported_not_confirmed(make_run):
    out = make_run([I("A", "", "sale", "77.70", "2026-03-01")],
                   [P("P1", "", "", "", "sale", "77.70", "0", "77.70", "2026-03-02")], [],
                   {"run": {"as_of": "2026-03-20"}})
    (m,) = out.result.matches
    assert m.rule == "R5" and m.status == "supported_unconfirmed"
    assert out.metrics["SAR"]["transaction_count_coverage"] == 0.0     # supported is not confirmed coverage
    assert out.metrics["SAR"]["monetary_coverage_including_supported"] == 1.0


def test_one_to_many_and_many_to_one(make_run):
    out = make_run(
        [I("O1", "", "sale", "90.00", "2026-03-01"),
         I("O2", "", "sale", "30.00", "2026-03-01"), I("O2", "", "sale", "20.00", "2026-03-01")],
        [P("P1", "TA", "O1", "", "sale", "50.00", "0", "50.00", "2026-03-01"),
         P("P2", "TB", "O1", "", "sale", "40.00", "0", "40.00", "2026-03-01"),
         P("P3", "TC", "O2", "", "sale", "50.00", "0", "50.00", "2026-03-01")], [], {"run": {"as_of": "2026-03-02"}})
    kinds = sorted((m.kind, m.rule, m.status) for m in out.result.matches)
    assert kinds == [("many_to_one", "R7", "confirmed"), ("one_to_many", "R6", "confirmed")]


def test_cross_currency_reference_is_never_matched(make_run):
    out = make_run([I("O1", "T1", "sale", "100.00", "2026-03-01", cur="EUR")],
                   [P("P1", "T1", "O1", "", "sale", "108.00", "0", "108.00", "2026-03-01", cur="USD")], [])
    assert out.result.matches == []
    assert categories(out) == [("currency_mismatch", "insufficient_evidence")] * 2 + \
        [("settled_not_paid_out", "supported_unconfirmed")]
    assert set(out.bridge) == {"EUR", "USD"}              # never aggregated across currencies
    assert out.bridge["EUR"]["identity_holds"] and out.bridge["USD"]["identity_holds"]


def test_partial_settlement_and_overpayment(make_run):
    out = make_run([I("O1", "T1", "sale", "800.00", "2026-03-01"), I("O2", "T2", "sale", "300.00", "2026-03-01")],
                   [P("P1", "T1", "O1", "", "sale", "600.00", "0", "600.00", "2026-03-01"),
                    P("P2", "T2", "O2", "", "sale", "305.00", "0", "305.00", "2026-03-01")], [],
                   {"run": {"as_of": "2026-03-10"}})
    exc = {x.category: x for x in out.result.exceptions}
    assert exc["partial_settlement"].amount_minor == -20000 and exc["partial_settlement"].status == "supported_unconfirmed"
    assert exc["amount_mismatch"].amount_minor == 500 and exc["amount_mismatch"].status == "unexplained"


def test_rounding_tolerance_is_opt_in(make_run):
    rows = ([I("O1", "T1", "sale", "10.00", "2026-03-01")], [P("P1", "T1", "O1", "", "sale", "10.01", "0", "10.01", "2026-03-01")], [])
    strict = make_run(*rows)
    assert ("amount_mismatch", "unexplained") in categories(strict)
    tolerant = make_run(*rows, {"run": {"rounding_tolerance_minor": 1}})
    assert ("rounding_difference", "supported_unconfirmed") in categories(tolerant)


def test_chargeback_reversal_and_reserve_movements(make_run):
    out = make_run([I("O1", "T1", "sale", "100.00", "2026-03-01")],
                   [P("P1", "T1", "O1", "", "sale", "100.00", "0", "100.00", "2026-03-01"),
                    P("P2", "CB1", "", "T1", "chargeback", "-100.00", "-15.00", "-115.00", "2026-03-02"),
                    P("P3", "CR1", "", "T1", "chargeback_reversal", "100.00", "0", "100.00", "2026-03-03"),
                    P("P4", "", "", "", "reserve_hold", "-20.00", "", "-20.00", "2026-03-03"),
                    P("P5", "", "", "", "reserve_release", "5.00", "", "5.00", "2026-03-04")], [],
                   {"run": {"as_of": "2026-03-05"}})
    lines = bridge_lines(out, "SAR")
    assert lines[("chargeback", "confirmed")] == -10000
    assert lines[("chargeback_reversal", "confirmed")] == 10000
    assert lines[("provider_fees", "confirmed")] == -1500          # the chargeback fee
    assert lines[("reserve_movement", "confirmed")] == -1500       # -20 + 5
    rels = {(a, r) for a, b, r in out.result.links}
    assert ("PSP-000003", "chargeback_of") in rels and ("PSP-000004", "reversal_of") in rels
    # group net 100 - 115 + 100 - 20 + 5 = 70.00, never paid out in the files
    assert lines[("settled_not_paid_out", "supported_unconfirmed")] == -7000


def test_failed_payout_split_and_combined_deposits(make_run):
    prov = [P("P1", "T1", "O1", "", "sale", "100.00", "0", "100.00", "2026-03-01", "B1"),
            P("P2", "T2", "O2", "", "sale", "60.00", "0", "60.00", "2026-03-01", "B2"),
            P("P3", "T3", "O3", "", "sale", "40.00", "0", "40.00", "2026-03-01", "B3"),
            P("P4", "T4", "O4", "", "sale", "25.00", "0", "25.00", "2026-03-01", "B4"),
            P("X1", "", "", "", "payout", "-100.00", "", "", "2026-03-03", "B1", "PO1"),
            P("X2", "", "", "", "payout", "-60.00", "", "", "2026-03-03", "B2", "PO2"),
            P("X3", "", "", "", "payout", "-40.00", "", "", "2026-03-03", "B3", "PO3"),
            P("X4", "", "", "", "payout", "-25.00", "", "", "2026-03-03", "B4", "PO4"),
            P("X5", "", "", "", "payout_failure", "25.00", "", "", "2026-03-04", "", "PO4")]
    internal = [I(f"O{i}", f"T{i}", "sale", a, "2026-03-01") for i, a in ((1, "100.00"), (2, "60.00"), (3, "40.00"), (4, "25.00"))]
    bank = [B("2026-03-04", "TRF PO1 PART 1", "70.00"), B("2026-03-04", "TRF PO1 PART 2", "30.00"),
            B("2026-03-04", "WIRE PO2 PO3", "100.00")]
    out = make_run(internal, prov, bank, {"run": {"as_of": "2026-03-10"}})
    assert out.result.valid
    pm = sorted((m.kind, m.status) for m in out.result.matches if m.layer == "payout")
    assert pm == [("many_to_one", "confirmed"), ("one_to_many", "confirmed")]
    lines = bridge_lines(out, "SAR")
    assert lines == {("failed_payout", "confirmed"): -2500}   # funds back at the provider, not in the bank


def test_missing_identifiers_and_timing(make_run):
    out = make_run([I("O1", "T1", "sale", "10.00", "2026-03-01"), I("O2", "T2", "sale", "20.00", "2026-03-19")], [], [],
                   {"run": {"as_of": "2026-03-20", "settlement_lag_days": 3}})
    assert categories(out) == [("missing_provider_record", "unexplained"), ("settlement_timing", "supported_unconfirmed")]


def test_zero_activity_metrics_are_none_not_zero(make_run):
    out = make_run([], [], [B("2026-03-01", "INTEREST", "1.00")])
    m = out.metrics["SAR"]
    assert m["transaction_count_coverage"] is None and m["monetary_coverage_confirmed"] is None
    assert out.result.valid


def test_balance_movement_check(make_run):
    prov = [P("P1", "T1", "O1", "", "sale", "100.00", "-3.00", "97.00", "2026-03-01"),
            P("X1", "", "", "", "payout", "-97.00", "", "", "2026-03-03", "B1", "PO1")]
    ok = make_run([], prov, [], {"balances": {"SAR": {"opening": "50.00", "closing": "50.00"}}})
    assert ok.balance_checks[0]["passed"]
    bad = make_run([], prov, [], {"balances": {"SAR": {"opening": "50.00", "closing": "60.00"}}})
    assert not bad.balance_checks[0]["passed"] and bad.balance_checks[0]["difference_minor"] == 1000
