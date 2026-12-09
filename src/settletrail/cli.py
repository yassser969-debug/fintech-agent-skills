"""Command-line interface.

Exit codes:
    0  reconciliation completed and every invariant passed
    1  usage, configuration or file error
    2  reconciliation completed but an invariant failed (outputs marked INVALID)
    3  stopped: a material ambiguity needs a human decision (see clarification.json)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__

EXIT_OK, EXIT_ERROR, EXIT_INVALID, EXIT_CLARIFY = 0, 1, 2, 3


def _paths(args):
    from .model import Source
    return {Source.INTERNAL: Path(args.internal), Source.PROVIDER: Path(args.provider), Source.BANK: Path(args.bank)}


def _load_cfg(args):
    import datetime as dt

    from .config import load_config
    cfg = load_config(args.config)
    if getattr(args, "as_of", None):
        cfg.as_of = dt.date.fromisoformat(args.as_of)
    return cfg


def _print_summary(out, written, out_dir):
    r = out.result
    print(f"SettleTrail {__version__} - as of {r.as_of}  ({'VALID' if r.valid else 'INVALID'})")
    if out.scenario:
        print(f"  {out.scenario['label']}: {out.scenario['name']}")
    for cur, br in out.bridge.items():
        m = out.metrics[cur]
        f = lambda v: out.fmt(v, cur)
        print(f"  {cur}: internal {f(br['internal_total_minor'])} -> bank {f(br['bank_total_minor'])}; "
              f"net difference {f(br['signed_net_difference_minor'])}; confirmed {f(br['confirmed_explained_minor'])}; "
              f"not confirmed {f(br['not_confirmed_minor'])}; unresolved exposure {f(m['unresolved_gross_exposure_minor'])}")
    by = {}
    for x in r.exceptions:
        by[x.status] = by.get(x.status, 0) + 1
    print(f"  matches {len(r.matches)}, exceptions {len(r.exceptions)} {by}, review items {len(out.queue)}")
    for inv in r.invariants:
        if not inv["passed"]:
            print(f"  INVARIANT FAILED: {inv['invariant']}: {inv['detail']}")
    print(f"  {len(written)} files written to {out_dir}")


def _check_out_dir(paths, out_dir):
    from .reports import OUTPUT_NAMES
    out = Path(out_dir)
    if out.exists() and not out.is_dir():
        raise ValueError(f"--out {out_dir} exists and is not a directory.")
    for p in paths.values():
        p = Path(p)
        if p.name in OUTPUT_NAMES and out.exists() and p.resolve().parent == out.resolve():
            raise ValueError(f"Input file {p} would be overwritten by the outputs; choose another --out directory.")


def _run_and_write(paths, cfg, out_dir, args, scenario=None):
    from . import pipeline, reports
    from .intake import ClarificationRequired
    _check_out_dir(paths, out_dir)
    if Path(out_dir).is_dir():
        reports.clear_outputs(Path(out_dir))
    try:
        out = pipeline.run(paths, cfg)
        if scenario is not None:
            out = pipeline.run_scenario(out, paths, scenario)
    except ClarificationRequired as exc:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "clarification.json").write_text(json.dumps(
            {"status": "clarification_required", **exc.as_dict()}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"CLARIFICATION REQUIRED [{exc.source.value}] {exc.field}: {exc.question}", file=sys.stderr)
        if exc.options:
            print("  options: " + "; ".join(exc.options), file=sys.stderr)
        return EXIT_CLARIFY
    try:
        written = reports.write_all(out, Path(out_dir), xlsx=not args.no_xlsx, html=not args.no_html)
    except BaseException:
        reports.clear_outputs(Path(out_dir))  # never leave a partial set of outputs
        raise
    if not args.quiet:
        _print_summary(out, written, out_dir)
    return EXIT_OK if out.result.valid else EXIT_INVALID


def cmd_reconcile(args):
    return _run_and_write(_paths(args), _load_cfg(args), args.out, args)


def cmd_scenario(args):
    from .pipeline import load_scenario
    return _run_and_write(_paths(args), _load_cfg(args), args.out, args, scenario=load_scenario(Path(args.scenario)))


def cmd_demo(args):
    from .config import load_config
    from .model import Source
    from .synth import generate
    data_dir = Path(args.out) / "input"
    gt = generate(data_dir, profile="basic", seed=args.seed)
    cfg = load_config(data_dir / "settletrail.toml")
    args.config = str(data_dir / "settletrail.toml")
    code = _run_and_write({Source(k): data_dir / v for k, v in gt["files"].items()}, cfg, Path(args.out) / "output", args)
    if not args.quiet:
        print(f"  synthetic demo data (seed {args.seed}) in {data_dir}")
    return code


def cmd_generate(args):
    from .synth import PROFILES, generate
    if args.profile not in PROFILES:
        print(f"Unknown profile {args.profile!r}; choose from {sorted(PROFILES)}", file=sys.stderr)
        return EXIT_ERROR
    gt = generate(Path(args.out), profile=args.profile, seed=args.seed, size=args.size)
    print(f"Generated profile '{args.profile}' (seed {args.seed}) in {args.out}: "
          f"{gt['counts']['internal']} internal, {gt['counts']['provider']} provider, {gt['counts']['bank']} bank rows")
    return EXIT_OK


def cmd_validate(args):
    """Intake and data-quality check only; no reconciliation."""
    from . import intake, money
    from .model import Source
    cfg = _load_cfg(args)
    table = money.CurrencyTable.default(cfg.currencies)
    report = {}
    code = EXIT_OK
    for src, p in _paths(args).items():
        try:
            l = intake.load_source(p, src, cfg, table)
            report[src.value] = {"rows_read": l.rows_read, "events": len(l.events), "excluded_rows": len(l.excluded_rows),
                                 "resolved_settings": l.resolved_settings,
                                 "issues": [i.as_dict() for i in l.issues]}
        except intake.ClarificationRequired as exc:
            report[src.value] = {"status": "clarification_required", **exc.as_dict()}
            code = EXIT_CLARIFY
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    _ = Source
    return code


class _Parser(argparse.ArgumentParser):
    """Usage errors exit with 1; exit code 2 is reserved for failed invariants."""

    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def build_parser():
    ap = _Parser(prog="settletrail",
                                 description="Explainable, local-first payment settlement reconciliation. "
                                             "Read-only: never initiates payments, postings or transfers.")
    ap.add_argument("--version", action="version", version=f"settletrail {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p, out_required=True):
        p.add_argument("--internal", required=True, help="Internal sales/order records (CSV or XLSX)")
        p.add_argument("--provider", required=True, help="Payment provider settlement report (CSV or XLSX)")
        p.add_argument("--bank", required=True, help="Bank statement lines (CSV or XLSX)")
        p.add_argument("--config", help="settletrail.toml (optional)")
        p.add_argument("--as-of", help="As-of date (YYYY-MM-DD); defaults to the config or the latest date in the data")
        if out_required:
            p.add_argument("--out", required=True, help="Output directory")
            p.add_argument("--no-xlsx", action="store_true", help="Skip the Excel workpaper")
            p.add_argument("--no-html", action="store_true", help="Skip the HTML report")
            p.add_argument("--quiet", action="store_true")

    p = sub.add_parser("reconcile", help="Run a three-way reconciliation")
    common(p)
    p.set_defaults(func=cmd_reconcile)
    p = sub.add_parser("scenario", help="Run a HYPOTHETICAL scenario and compare it with the baseline")
    common(p)
    p.add_argument("--scenario", required=True, help="Scenario TOML file")
    p.set_defaults(func=cmd_scenario)
    p = sub.add_parser("validate", help="Check intake and data quality without reconciling")
    common(p, out_required=False)
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("demo", help="Generate synthetic SAR data and reconcile it")
    p.add_argument("--out", default="settletrail-demo")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--no-xlsx", action="store_true")
    p.add_argument("--no-html", action="store_true")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_demo)
    p = sub.add_parser("generate", help="Generate a synthetic dataset with ground truth")
    p.add_argument("--profile", default="basic")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--size", type=int, default=None, help="Number of orders (profile default if omitted)")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_generate)
    return ap


def main(argv=None) -> int:
    from .config import ConfigError
    from .intake import IntakeError
    from .engine import InvariantViolation
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):  # pragma: no cover - non-standard streams
            pass
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except InvariantViolation as exc:
        print(f"error: internal consistency check failed, no outputs written: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except (ConfigError, IntakeError, ValueError, OSError, ArithmeticError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:  # last resort: no tracebacks for data problems
        print(f"error: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR
