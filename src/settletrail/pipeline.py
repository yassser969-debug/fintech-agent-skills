"""End-to-end run: intake -> reconciliation -> analysis -> manifest. Also hypothetical scenarios."""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import platform
import tomllib
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from . import __version__, analysis, engine, intake, money
from .config import ConfigError, RunConfig, apply_config
from .model import SCHEMA_VERSION, Source

METHODOLOGY_VERSION = "1.0"


@dataclass
class RunOutput:
    config: RunConfig
    table: money.CurrencyTable
    loaded: dict[Source, "intake.LoadedSource"]
    result: engine.Result
    bridge: dict
    metrics: dict
    queue: list
    gaps: list
    graph: dict
    balance_checks: list
    manifest: dict = field(default_factory=dict)
    scenario: dict | None = None

    def fmt(self, minor: int, currency: str) -> str:
        return money.format_minor(minor, currency, self.table)


def run(paths: dict[Source, Path], cfg: RunConfig, *, exclude: set[str] | None = None,
        extra: dict[Source, list[Path]] | None = None) -> RunOutput:
    table = money.CurrencyTable.default(cfg.currencies)
    before = {s: intake.file_sha256(Path(p)) for s, p in paths.items()}
    loaded = {s: intake.load_source(Path(p), s, cfg, table) for s, p in paths.items()}
    for s, l in loaded.items():
        if l.rows_read == 0:
            l.issues.append(intake.Issue("warning", "no_data_rows", s.value,
                                         f"{Path(paths[s]).name} has a header but no data rows; check that this is expected "
                                         "for the period.", None, None))
        if not l.events and l.excluded_rows:
            first = next((i.message for i in l.issues if i.severity == "error"), "")
            raise intake.IntakeError(
                f"[{s.value}] all {len(l.excluded_rows)} rows of {Path(paths[s]).name} were excluded "
                f"(first error: {first}). Check the configuration (date_format, columns, sign conventions).")
    events = {s: list(l.events) for s, l in loaded.items()}
    for s, extra_paths in (extra or {}).items():
        for i, p in enumerate(extra_paths, start=1):
            more = intake.load_source(Path(p), s, cfg, table)
            # Prefix keeps IDs distinct from the baseline file's rows.
            events[s].extend(_reprefix(more.events, f"X{i}"))
    if exclude:
        for s in events:
            events[s] = [e for e in events[s] if e.event_id not in exclude]
    issues = [i for l in loaded.values() for i in l.issues]
    result = engine.reconcile(events[Source.INTERNAL], events[Source.PROVIDER], events[Source.BANK], cfg, issues)
    bridge = analysis.build_bridge(result)
    out = RunOutput(cfg, table, loaded, result, bridge, analysis.metrics(result, bridge),
                    analysis.review_queue(result), [], {}, [])
    out.gaps = analysis.evidence_gaps(result, out.fmt)
    out.graph = analysis.evidence_graph(result, bridge)
    out.balance_checks = _balance_checks(result, cfg, table)
    after = {s: intake.file_sha256(Path(p)) for s, p in paths.items()}
    result.invariants.append({"invariant": "inputs_unchanged", "passed": before == after,
                              "detail": "input file hashes identical before and after the run" if before == after else "INPUT FILE CHANGED DURING RUN"})
    dq_errors = sum(1 for i in issues if i.severity == "error")
    excluded = sum(len(l.excluded_rows) for l in loaded.values())
    dq_ids = {i.event_id for i in issues if i.severity in ("error",) or i.code == "non_settling_event"}
    result.invariants.append({"invariant": "validation_failures_reported", "passed": len(dq_ids) == excluded,
                              "detail": f"{excluded} excluded rows, {dq_errors} error issues covering {len(dq_ids)} rows"})
    for s, l in loaded.items():
        errored = len({i.event_id for i in l.issues if i.severity == "error"})
        share = errored / l.rows_read if l.rows_read else 0.0
        result.invariants.append({
            "invariant": f"usable_rows_{s.value}", "passed": share <= cfg.max_error_row_share,
            "detail": f"{errored} of {l.rows_read} {s.value} rows rejected as invalid ({share:.1%}; limit "
                      f"{cfg.max_error_row_share:.0%}, setting max_error_row_share)"})
    out.manifest = build_manifest(out, paths)
    return out


def _reprefix(events, tag):
    from dataclasses import replace
    return [replace(e, event_id=f"{e.event_id}-{tag}") for e in events]


def _balance_checks(result, cfg: RunConfig, table) -> list[dict]:
    checks = []
    for cur, bal in sorted(cfg.balances.items()):
        try:
            opening = money.to_minor(money.parse_amount(bal["opening"], money.DOT_DECIMAL), cur, table)
            closing = money.to_minor(money.parse_amount(bal["closing"], money.DOT_DECIMAL), cur, table)
        except money.AmountError as exc:
            checks.append({"currency": cur, "passed": False, "detail": f"Invalid balance configuration: {exc}"})
            continue
        t = result.totals.get(cur, {})
        movements = t.get("provider_net", 0)
        payouts = t.get("provider_payout", 0) + t.get("provider_payout_failure", 0)
        computed = opening + movements + payouts
        checks.append({
            "currency": cur, "opening_minor": opening, "movements_minor": movements, "payouts_minor": payouts,
            "computed_closing_minor": computed, "reported_closing_minor": closing,
            "difference_minor": closing - computed, "passed": computed == closing,
            "formula": "opening + signed balance movements + payouts (negative) + payout failures (positive) = closing",
        })
    return checks


def _canonical(obj) -> str:
    def default(o):
        if isinstance(o, (dt.date, dt.datetime)):
            return o.isoformat()
        if isinstance(o, Decimal):
            return str(o)
        if isinstance(o, set):
            return sorted(o)
        if hasattr(o, "value"):
            return o.value
        return str(o)
    return json.dumps(obj, sort_keys=True, default=default, ensure_ascii=False, separators=(",", ":"))


def content_fingerprint(out: RunOutput) -> str:
    """Hash of the financial content only (no timestamps, no file paths)."""
    r = out.result
    payload = {
        "matches": [vars(m) for m in r.matches],
        "exceptions": [vars(x) for x in r.exceptions],
        "bridge": out.bridge,
        "totals": r.totals,
        "invariants": [{k: v for k, v in i.items()} for i in r.invariants],
    }
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def build_manifest(out: RunOutput, paths) -> dict:
    r = out.result
    return {
        "schema": "settletrail.manifest/1",
        "reproducible": {
            "engine_version": __version__,
            "methodology_version": METHODOLOGY_VERSION,
            "ruleset_version": engine.RULESET_VERSION,
            "event_schema_version": SCHEMA_VERSION,
            "as_of": r.as_of.isoformat(),
            "config_fingerprint": out.config.fingerprint(),
            "inputs": {
                s.value: {"file": l.file, "sha256": l.file_sha256, "rows_read": l.rows_read,
                          "events": len(l.events), "excluded_rows": len(l.excluded_rows),
                          "resolved_settings": l.resolved_settings}
                for s, l in sorted(out.loaded.items(), key=lambda kv: kv[0].value)
            },
            "rules": engine.RULES,
            "invariants": r.invariants,
            "valid": r.valid,
            "content_fingerprint": content_fingerprint(out),
        },
        "volatile": {
            "generated_at_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
            "python": platform.python_version(),
            "platform": platform.system(),
        },
        "privacy": "Generated locally. SettleTrail sends no data, fingerprints or file names to any network service.",
    }


# ---------------------------------------------------------------------------
# Hypothetical scenarios
# ---------------------------------------------------------------------------

def load_scenario(path: Path) -> dict:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    allowed = {"name", "description", "exclude_records", "run", "extra_files"}
    bad = set(data) - allowed
    if bad:
        raise ConfigError(f"Unknown scenario keys: {sorted(bad)}; allowed: {sorted(allowed)}")
    if "name" not in data:
        raise ConfigError("A scenario needs a name.")
    excl = data.get("exclude_records", [])
    if not isinstance(excl, list) or not all(isinstance(x, str) for x in excl):
        raise ConfigError("exclude_records must be a list of record IDs, e.g. [\"INT-000004\"].")
    base = Path(path).parent
    extra = {}
    for src, files in data.get("extra_files", {}).items():
        extra[Source(src)] = [(base / f).resolve() for f in files]
    return {"name": str(data["name"]), "description": str(data.get("description", "")),
            "exclude_records": sorted(set(data.get("exclude_records", []))),
            "run": data.get("run", {}), "extra_files": extra}


def run_scenario(baseline: RunOutput, paths, scenario: dict) -> RunOutput:
    cfg = copy.deepcopy(baseline.config)
    if scenario["run"]:
        cfg = apply_config(cfg, {"run": scenario["run"]})
    if cfg.as_of is None:
        cfg.as_of = baseline.result.as_of  # keep the baseline as-of date unless the scenario changes it
    unknown = [i for i in scenario["exclude_records"] if i not in baseline.result.events]
    if unknown:
        raise ConfigError(f"Scenario excludes unknown record IDs: {unknown}")
    hyp = run(paths, cfg, exclude=set(scenario["exclude_records"]), extra=scenario["extra_files"])
    hyp.scenario = {
        "label": "HYPOTHETICAL - analyst scenario, not a confirmed finding",
        "name": scenario["name"], "description": scenario["description"],
        "assumptions": {
            "excluded_records": scenario["exclude_records"],
            "config_overrides": scenario["run"],
            "extra_files": {s.value: [p.name for p in v] for s, v in scenario["extra_files"].items()},
        },
        "comparison": compare(baseline, hyp),
    }
    return hyp


def compare(base: RunOutput, hyp: RunOutput) -> dict:
    comp = {}
    for cur in sorted(set(base.bridge) | set(hyp.bridge)):
        b, h = base.bridge.get(cur), hyp.bridge.get(cur)

        def lines(br):
            return {(l["category"], l["status"]): l["amount_minor"] for l in (br or {}).get("lines", [])}
        bl, hl = lines(b), lines(h)
        deltas = []
        for key in sorted(set(bl) | set(hl)):
            if bl.get(key, 0) != hl.get(key, 0):
                deltas.append({"category": key[0], "status": key[1], "baseline_minor": bl.get(key, 0),
                               "scenario_minor": hl.get(key, 0), "change_minor": hl.get(key, 0) - bl.get(key, 0)})
        bm, hm = base.metrics.get(cur, {}), hyp.metrics.get(cur, {})
        comp[cur] = {
            "unresolved_gross_exposure_minor": {"baseline": bm.get("unresolved_gross_exposure_minor"),
                                                "scenario": hm.get("unresolved_gross_exposure_minor")},
            "not_confirmed_minor": {"baseline": (b or {}).get("not_confirmed_minor"), "scenario": (h or {}).get("not_confirmed_minor")},
            "internal_total_minor": {"baseline": (b or {}).get("internal_total_minor"), "scenario": (h or {}).get("internal_total_minor")},
            "bank_total_minor": {"baseline": (b or {}).get("bank_total_minor"), "scenario": (h or {}).get("bank_total_minor")},
            "line_changes": deltas,
        }
    return comp
