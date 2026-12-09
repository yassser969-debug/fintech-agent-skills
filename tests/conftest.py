import csv
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from settletrail import pipeline  # noqa: E402
from settletrail.config import RunConfig, apply_config  # noqa: E402
from settletrail.model import Source  # noqa: E402


def write_csv(path: Path, header, rows, delimiter=","):
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter=delimiter)
        w.writerow(header)
        w.writerows(rows)
    return path


INTERNAL_H = ["order_id", "transaction_id", "type", "amount", "currency", "date", "recorded_fee"]
PROVIDER_H = ["record_id", "transaction_id", "order_id", "original_ref", "type", "gross", "fee", "net", "currency",
              "date", "batch", "payout_id"]
BANK_H = ["date", "description", "amount", "currency"]


@pytest.fixture
def make_run(tmp_path):
    """Write three CSV files and run the pipeline. Returns the RunOutput."""
    def _run(internal, provider, bank, config=None, *, internal_h=INTERNAL_H, provider_h=PROVIDER_H, bank_h=BANK_H):
        paths = {
            Source.INTERNAL: write_csv(tmp_path / "internal.csv", internal_h, internal),
            Source.PROVIDER: write_csv(tmp_path / "provider.csv", provider_h, provider),
            Source.BANK: write_csv(tmp_path / "bank.csv", bank_h, bank),
        }
        cfg = apply_config(RunConfig(), config or {})
        return pipeline.run(paths, cfg)
    return _run


def bridge_lines(out, currency):
    return {(l["category"], l["status"]): l["amount_minor"] for l in out.bridge[currency]["lines"]}


def categories(out):
    return sorted((x.category, x.status) for x in out.result.exceptions)
