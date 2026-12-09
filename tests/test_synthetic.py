"""Every synthetic profile is reconciled against its independently specified ground truth."""
import pytest

from settletrail import pipeline, synth
from settletrail.config import load_config
from settletrail.model import Source


@pytest.mark.parametrize("profile", sorted(synth.PROFILES))
def test_profile_against_ground_truth(tmp_path, profile):
    gt = synth.generate(tmp_path, profile, seed=11, size=300 if profile == "large" else None)
    out = pipeline.run({Source(k): tmp_path / v for k, v in gt["files"].items()}, load_config(tmp_path / "settletrail.toml"))
    assert out.result.valid, [i for i in out.result.invariants if not i["passed"]]
    ev = synth.evaluate(out.result, gt)
    assert ev["transaction_pairs"]["false_confirmations"] == 0
    assert ev["payout_links"]["false_confirmations"] == 0
    assert ev["injected_scenarios"]["missed"] == []
    assert ev["injected_scenarios"]["status_mismatch"] == []
    assert ev["data_quality"]["missed"] == []
    assert ev["transaction_pairs"]["recall_confirmed_or_supported"] == 1.0


def test_generator_is_seeded(tmp_path):
    a = synth.generate(tmp_path / "a", "basic", seed=3)
    b = synth.generate(tmp_path / "b", "basic", seed=3)
    c = synth.generate(tmp_path / "c", "basic", seed=4)
    assert (tmp_path / "a" / "provider.csv").read_bytes() == (tmp_path / "b" / "provider.csv").read_bytes()
    assert (tmp_path / "a" / "provider.csv").read_bytes() != (tmp_path / "c" / "provider.csv").read_bytes()
    assert a["expected"] == b["expected"]
    _ = c
