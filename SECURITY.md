# Security policy

## Supported versions
Only the latest release (currently 0.1.x) receives fixes.

## Reporting a vulnerability
Please use GitHub's private vulnerability reporting ("Security" tab -> "Report a vulnerability").
Do not open a public issue for security problems, and **never attach real financial data**: reproduce
the problem with synthetic files (`settletrail generate`).

## Security design
- Local processing only. The engine contains no network code and sends no telemetry.
- Input files are untrusted: size and row limits, UTF-8 and NUL checks, XLSX read with openpyxl in
  read-only, values-only mode; cell text is never evaluated.
- Output protection: CSV/XLSX cells beginning with `=`, `+`, `-`, `@`, tab or CR are prefixed with `'`;
  the workpaper contains no formulas; the HTML report escapes all values and loads no external
  resources.
- Inputs are hashed before and after each run to show they were not modified.
- Read-only by design: no payments, transfers, refunds or postings.
- The Agent Skill instructs host agents not to transmit raw files without permission. Host agents
  (Claude Code, Codex and others) process conversation content under their own settings and
  policies; SettleTrail cannot control that.

## Dependency checks
`pip-audit` runs in CI. Results of the release audit are in `docs/security-review.md`.
