# Changelog

## 0.1.0 - 2026-12-09

First public release.

- Three-way reconciliation of internal records, provider settlement reports and bank statements.
- Strict CSV/XLSX intake: English and Arabic headers, Arabic-Indic digits, decimal and date
  convention inference with clarification requests (exit code 3) on ambiguity.
- Integer minor-unit arithmetic with ISO 4217 exponents; no rounding, no currency conversion.
- Staged conservative matching (rules R1-R10), duplicate and conflict detection, settlement-group
  and payout layers, split and combined bank deposits, failed payouts.
- Exception investigation with five evidence statuses, explanations, calculations and evidence needed.
- Per-currency reconciliation bridge with runtime invariants; INVALID outputs on failure (exit code 2).
- Metrics, explainable review queue, evidence gaps, JSON evidence graph, run manifest.
- Outputs: JSON, CSV, 10-sheet Excel workpaper, self-contained HTML report.
- Hypothetical scenarios compared with the baseline.
- Seeded synthetic data generator with ground truth (basic, advanced, precision, arabic,
  adversarial, large) and benchmark script.
- Agent Skill `payment-settlement-reconciliation` (agentskills.io format).
- Independent pre-release review: 17 findings fixed before release, each with a regression test
  (see `docs/security-review.md`).

Methodology 1.0, rule set 2026.12-r1, event schema 1.
