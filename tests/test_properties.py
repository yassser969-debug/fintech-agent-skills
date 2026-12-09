"""Property-based tests: invariants must hold for arbitrary generated inputs."""
import random
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

from conftest import BANK_H, INTERNAL_H, PROVIDER_H, write_csv
from settletrail import pipeline
from settletrail.config import RunConfig, apply_config
from settletrail.model import Source

order = st.fixed_dictionaries({
    "amount": st.integers(1, 500) .map(lambda x: x * 100 // 4),   # few distinct values -> many equal amounts
    "day": st.integers(1, 10),
    "in_internal": st.booleans(), "in_provider": st.booleans(),
    "txn_ref": st.booleans(), "psp_delta": st.sampled_from([0, 0, 0, -100, 100]),
    "fee": st.integers(0, 300), "duplicate": st.integers(0, 6).map(lambda x: x == 0),
    "currency": st.sampled_from(["SAR", "SAR", "EUR"]), "batch": st.integers(1, 3),
})
bank_extra = st.lists(st.tuples(st.integers(1, 12), st.integers(1, 9999)), max_size=3)


def build(orders, extras, shuffle_seed=None):
    internal, provider, bank = [], [], []
    nets = {}
    for i, o in enumerate(orders):
        d = f"2026-03-{o['day']:02d}"
        tid = f"TX{i:05d}" if o["txn_ref"] else ""
        cur = o["currency"]
        amt = o["amount"]
        if o["in_internal"]:
            row = [f"O{i}", tid, "sale", f"{amt / 100:.2f}", cur, d, ""]
            internal.append(row)
            if o["duplicate"]:
                internal.append(list(row))
        if o["in_provider"]:
            g = amt + o["psp_delta"]
            if g <= 0:
                continue
            net = g - o["fee"]
            b = f"B{o['batch']}{cur}"
            provider.append([f"R{i}", tid, f"O{i}", "", "sale", f"{g / 100:.2f}", f"{-o['fee'] / 100:.2f}",
                             f"{net / 100:.2f}", cur, d, b, ""])
            nets[(b, cur)] = nets.get((b, cur), 0) + net
    for k, ((b, cur), net) in enumerate(sorted(nets.items())):
        provider.append([f"X{k}", "", "", "", "payout", f"{-net / 100:.2f}", "", "", cur, "2026-03-12", b, f"POUT{k}"])
        if k % 2 == 0:
            bank.append(["2026-03-13", f"SETTLEMENT POUT{k}", f"{net / 100:.2f}", cur])
    for day, amt in extras:
        bank.append([f"2026-03-{day:02d}", "OTHER", f"{amt / 100:.2f}", "SAR"])
    if shuffle_seed is not None:
        rng = random.Random(shuffle_seed)
        for lst in (internal, provider, bank):
            rng.shuffle(lst)
    return internal, provider, bank


def run(internal, provider, bank):
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        paths = {Source.INTERNAL: write_csv(td / "i.csv", INTERNAL_H, internal),
                 Source.PROVIDER: write_csv(td / "p.csv", PROVIDER_H, provider),
                 Source.BANK: write_csv(td / "b.csv", BANK_H, bank)}
        cfg = apply_config(RunConfig(), {"run": {"as_of": "2026-03-20"},
                                         "sources": {s: {"fee_sign": "signed"} for s in ("provider",)}})
        return pipeline.run(paths, cfg)


def summary(out):
    return {cur: sorted((l["category"], l["status"], l["amount_minor"], l["items"]) for l in br["lines"])
            for cur, br in out.bridge.items()}


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(order, max_size=25), bank_extra)
def test_invariants_hold_for_arbitrary_inputs(orders, extras):
    out = run(*build(orders, extras))
    # Financial invariants only: the usable-rows gate is a data-quality threshold, and this test
    # deliberately generates invalid rows.
    failed = [i for i in out.result.invariants if not i["passed"] and not i["invariant"].startswith("usable_rows_")]
    assert not failed, failed
    for cur, br in out.bridge.items():
        assert br["internal_total_minor"] + sum(l["amount_minor"] for l in br["lines"]) == br["bank_total_minor"]
        # positive and negative items are kept apart, never netted away
        for l in br["lines"]:
            assert l["positive_minor"] + l["negative_minor"] == l["amount_minor"]
    # unresolved items are never silently dropped
    for x in out.result.exceptions:
        assert x.status in ("confirmed", "supported_unconfirmed", "ambiguous", "insufficient_evidence", "unexplained")


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(order, max_size=20), bank_extra, st.integers(0, 10**6))
def test_row_order_does_not_change_financial_result(orders, extras, seed):
    a = run(*build(orders, extras))
    b = run(*build(orders, extras, shuffle_seed=seed))
    assert summary(a) == summary(b)


def test_repeated_runs_are_identical():
    orders = [{"amount": 1000 + i, "day": 1 + i % 5, "in_internal": True, "in_provider": i % 4 != 0, "txn_ref": i % 3 != 0,
               "psp_delta": 0, "fee": 25, "duplicate": i == 2, "currency": "SAR", "batch": 1 + i % 2} for i in range(30)]
    data = build(orders, [(3, 500)])
    fps = {run(*data).manifest["reproducible"]["content_fingerprint"] for _ in range(3)}
    assert len(fps) == 1
