# Known limitations (v0.1.0)

SettleTrail 0.1.0 is an early release. It has been tested on synthetic data only.

## Scope
- Three sources only: internal records, one provider report, one bank statement per run. Several
  providers can be reconciled in separate runs.
- No currency conversion. Cross-currency items are reported, not converted.
- No provider-specific adapters. Stripe-, Adyen-, Moyasar- or Tap-style exports work through header
  aliases and configurable mappings, but no provider export has been tested end to end with real
  files from that provider.
- Merchants are not partitioned: references must be unique across merchant accounts in one run.
- No general-ledger or journal-entry integration; the tool is read-only by design.
- Exceptions have no persistent resolution workflow (`resolution_status` is always `open`). Each run
  starts fresh; there is no period-to-period carry-forward.

## Methodology
- Ground truth for evaluation comes from the project's own generator. Perfect scores on it show the
  engine behaves as specified on those scenarios; they are not evidence of accuracy on real data.
- Settlement and payout lags are single numbers, not provider calendars (weekends, holidays,
  contractual schedules).
- Amount-based matching uses equal amounts only; tolerance applies to reference-linked pairs.
- A payout reference must appear as a whole token in the bank text. Banks that truncate or reformat
  references fall back to amount-based (supported) matching.
- Partial settlements are detected when amounts are linked by reference; whether the remainder will
  settle later is not tracked across runs.
- The balance-movement check needs balances supplied in configuration.

## Inputs
- CSV must be UTF-8. Legacy encodings (for example Windows-1256) must be re-exported.
- Dates only (no time zones). ISO date-times are truncated to the date as written.
- Excel formulas are read as their cached values (openpyxl `data_only`); a workbook saved without
  calculated values yields empty cells.
- Maximum 50 MB per file and 500,000 rows by default (configurable).

## Performance
Measured on an Apple M3 with 8 GB (see `benchmarks/results/results.md`): 50,000 orders (100,000 input
rows) reconcile in about 10 seconds, and the full report set takes about 24 seconds more; peak memory
was about 0.9 GB, mostly from building the Excel workpaper in memory. Very large datasets should use
`--no-xlsx`.

## Input and output handling
- Rows with more cells than the header (for example an unquoted thousands separator) are excluded,
  not repaired. Amounts of 10^15 or more major units are rejected.
- Text that begins with `=`, `+`, `-` or `@` is prefixed with `'` in CSV and XLSX outputs to prevent
  formula injection. A reference such as `-ABC` therefore appears as `'-ABC` in CSV files; strip the
  leading apostrophe before joining on such values. JSON outputs are not altered.
- Each run removes SettleTrail output files left in the output folder by an earlier run, so a folder
  never mixes two runs. Other files in the folder are not touched.

## Agent integration
- The skill follows the agentskills.io specification and passes the reference validator
  (`skills-ref`). Its wrapper was tested from a copied skill folder.
- Loading and running the skill inside Claude Code or OpenAI Codex has **not** been verified for this
  release. An attempt with the Codex CLI could not run because no model was available to the account
  used; it did not reach the skill.
- Host agents process conversation content according to their own settings and policies. The skill
  instructs the agent not to send raw files elsewhere, but cannot enforce it.

## Not provided
- No audit opinion, assurance, or compliance claim (accounting standards, PCI DSS, data protection).
- No fraud detection. Discrepancies are reported as items to investigate.
