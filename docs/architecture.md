# Architecture

```
skills/payment-settlement-reconciliation/      Agent Skill (instructions, references, templates)
  scripts/settletrail_run.py  --locates-->      src/settletrail/  (the only financial logic)

src/settletrail/
  money.py      decimal parsing, ISO 4217 minor units, Arabic-Indic digits, no rounding
  dates.py      column-level date-format inference; stops on ambiguity
  config.py     TOML configuration with strict key validation and fingerprint
  model.py      canonical Event, Provenance, Issue (schema version 1)
  intake.py     CSV/XLSX reading, header mapping (EN/AR), validation, sign and fee conventions
  engine.py     duplicates, matching layers, exceptions, bridge contributions, invariants
  analysis.py   bridge aggregation, metrics, review queue, evidence gaps, evidence graph
  pipeline.py   end-to-end run, input hashing, manifest, balance check, scenarios
  reports/      JSON/CSV writers, Excel workpaper, self-contained HTML report
  synth.py      seeded synthetic data generator and ground-truth evaluator
  cli.py        `settletrail` command
```

## Data flow

```
files --intake--> events + data-quality issues --engine--> matches, exceptions, contributions
     --analysis--> bridge, metrics, queue, gaps, graph --pipeline--> manifest --reports--> outputs
```

1. **Intake** reads each file once, maps headers, infers per-column decimal and date conventions, and
   raises `ClarificationRequired` (exit code 3) on any ambiguity that could change a result.
   Row-level problems exclude only the row.
2. **Engine** runs the staged rules in `docs/matching-rules.md`. Every event ends in exactly one
   place. Consuming an event twice raises immediately.
3. **Analysis** aggregates contributions into bridge lines and derives metrics. It reads results; it
   never changes them.
4. **Pipeline** hashes inputs before and after, adds pipeline-level invariants, and builds the
   manifest with reproducible and volatile parts separated.
5. **Reports** serialise the result. Untrusted text is neutralised (CSV/XLSX formula prefixes, HTML
   escaping). The workpaper contains values only, no formulas.

## Design decisions

| Decision | Reason |
|---|---|
| Integer minor units | Exact arithmetic; currency precision enforced at the boundary |
| Stop-and-ask on ambiguity | A wrong guess about `01/03` or `1,234` silently corrupts every figure |
| Evidence statuses instead of scores | Categorical statuses are explainable; a numeric score suggests a calibration that does not exist |
| Bridge built from a partition of events | Guarantees each amount is counted once, and makes the identity check meaningful |
| No subset-sum matching | Bounded runtime and no coincidental matches |
| JSON evidence graph, no database | A run is a few thousand nodes; plain files are inspectable and diffable |
| One runtime dependency (openpyxl) | Small attack surface; easy installation |
| Agent Skill calls the CLI | One implementation of the financial logic; the agent interprets outputs rather than computing them |

## Extending

- **Provider adapters**: header aliases and type labels can be configured today
  (`[sources.provider.columns]`, `[sources.provider.event_types]`). A dedicated adapter would be a
  function from a provider export to the canonical columns; it must not touch `engine.py`.
- **New rules**: see "Proposing a new rule" in `docs/matching-rules.md`.
- **New outputs**: add a writer in `reports/` that reads `RunOutput`; do not recompute figures.
