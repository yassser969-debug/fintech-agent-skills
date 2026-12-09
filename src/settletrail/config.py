"""Run configuration (TOML). Every option has a documented, conservative default."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .model import Source


class ConfigError(ValueError):
    pass


@dataclass
class SourceConfig:
    sheet: str | None = None
    delimiter: str | None = None            # None = detect among , ; tab |
    decimal_separator: str = "auto"         # "auto", ".", ","
    date_format: str | None = None          # strptime format; None = infer, stop if ambiguous
    sign_convention: str = "auto"           # "auto", "signed", "absolute"
    fee_sign: str = "auto"                  # "auto", "signed", "positive_deduction"
    currency: str | None = None             # only when the file has no currency column
    columns: dict[str, str] = field(default_factory=dict)       # canonical field -> header
    event_types: dict[str, str] = field(default_factory=dict)   # raw label -> canonical type


@dataclass
class ReviewConfig:
    materiality_minor: int = 10_000          # amount treated as "material" for priority (minor units)
    weight_impact: int = 3
    weight_status: int = 2
    weight_age: int = 1
    age_threshold_days: int = 7
    materiality_by_currency: dict[str, int] = field(default_factory=dict)  # overrides materiality_minor


@dataclass
class RunConfig:
    as_of: dt.date | None = None             # None = latest date found across inputs
    settlement_lag_days: int = 3             # sales younger than this may legitimately be unsettled
    payout_lag_days: int = 3                 # payouts younger than this may be in transit
    match_window_days: int = 3               # date window for amount/currency/date candidates
    rounding_tolerance_minor: int = 0        # differences up to this are labelled rounding (never auto-matched)
    max_file_mb: int = 50
    max_error_row_share: float = 0.2
    max_rows: int = 500_000
    max_candidates: int = 20                 # cap on alternatives kept per ambiguous item
    bank_include_patterns: list[str] = field(default_factory=list)  # keep only bank lines whose text contains one
    currencies: dict[str, int] = field(default_factory=dict)
    balances: dict[str, dict[str, str]] = field(default_factory=dict)  # {"SAR": {"opening": "0.00", "closing": "..."}}
    sources: dict[str, SourceConfig] = field(
        default_factory=lambda: {s.value: SourceConfig() for s in Source}
    )
    review: ReviewConfig = field(default_factory=ReviewConfig)

    def source(self, source: Source) -> SourceConfig:
        return self.sources[source.value]

    def fingerprint(self) -> str:
        payload = json.dumps(self.as_dict(), sort_keys=True, default=str, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def as_dict(self) -> dict:
        d = asdict(self)
        d["as_of"] = self.as_of.isoformat() if self.as_of else None
        return d


_RUN_KEYS = {
    "as_of", "settlement_lag_days", "payout_lag_days", "match_window_days",
    "rounding_tolerance_minor", "max_file_mb", "max_error_row_share", "max_rows", "max_candidates", "bank_include_patterns",
}
_SOURCE_KEYS = set(SourceConfig.__dataclass_fields__)
_REVIEW_KEYS = set(ReviewConfig.__dataclass_fields__)


def _nonneg_int(name, value):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ConfigError(f"{name} must be a non-negative integer, got {value!r}")
    return value


def load_config(path: str | Path | None) -> RunConfig:
    cfg = RunConfig()
    if path is None:
        return cfg
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Cannot read configuration {Path(path).name}: {exc}") from exc
    return apply_config(cfg, data)


def apply_config(cfg: RunConfig, data: dict) -> RunConfig:
    unknown = set(data) - {"run", "currencies", "sources", "review", "balances"}
    if unknown:
        raise ConfigError(f"Unknown configuration sections: {sorted(unknown)}")
    run = data.get("run", {})
    bad = set(run) - _RUN_KEYS
    if bad:
        raise ConfigError(f"Unknown [run] keys: {sorted(bad)}")
    for key, value in run.items():
        if key == "as_of":
            cfg.as_of = value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))
        elif key == "bank_include_patterns":
            if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
                raise ConfigError("bank_include_patterns must be a list of non-empty strings")
            cfg.bank_include_patterns = list(value)
        elif key == "max_error_row_share":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                raise ConfigError("max_error_row_share must be a number from 0 to 1, e.g. 0.2")
            cfg.max_error_row_share = float(value)
        else:
            setattr(cfg, key, _nonneg_int(key, value))
    cfg.currencies = {str(k).upper(): v for k, v in data.get("currencies", {}).items()}
    for cur, bal in data.get("balances", {}).items():
        if not isinstance(bal, dict) or set(bal) - {"opening", "closing"} or not {"opening", "closing"} <= set(bal):
            raise ConfigError(f"[balances.{cur}] needs exactly 'opening' and 'closing' (as strings, e.g. \"1250.00\")")
        cfg.balances[str(cur).upper()] = {k: str(v) for k, v in bal.items()}
    for name, sdata in data.get("sources", {}).items():
        if name not in cfg.sources:
            raise ConfigError(f"Unknown source {name!r}; expected internal, provider or bank")
        bad = set(sdata) - _SOURCE_KEYS
        if bad:
            raise ConfigError(f"Unknown keys for source {name}: {sorted(bad)}")
        sc = cfg.sources[name]
        for key, value in sdata.items():
            setattr(sc, key, dict(value) if isinstance(value, dict) else value)
        if sc.decimal_separator not in ("auto", ".", ","):
            raise ConfigError(f"{name}.decimal_separator must be auto, '.' or ','")
        if sc.sign_convention not in ("auto", "signed", "absolute"):
            raise ConfigError(f"{name}.sign_convention must be auto, signed or absolute")
        if sc.fee_sign not in ("auto", "signed", "positive_deduction"):
            raise ConfigError(f"{name}.fee_sign must be auto, signed or positive_deduction")
    review = data.get("review", {})
    bad = set(review) - _REVIEW_KEYS
    if bad:
        raise ConfigError(f"Unknown [review] keys: {sorted(bad)}")
    for key, value in review.items():
        if key == "materiality_by_currency":
            cfg.review.materiality_by_currency = {str(k).upper(): _nonneg_int(f"materiality {k}", v) for k, v in value.items()}
        else:
            setattr(cfg.review, key, _nonneg_int(key, value))
    return cfg
