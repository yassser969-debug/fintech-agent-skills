# Competitive research

Research carried out on 2026-12-09. Repository contents were downloaded as archives and read
directly (source, skills and tests), not only their READMEs. Findings describe what was observed in
that snapshot; projects change, and nothing here is a judgement of their overall quality.

## Sources examined

| Source | What it is | Licence | Observed |
|---|---|---|---|
| [anthropics/financial-services](https://github.com/anthropics/financial-services) | Plugins, skills and managed-agent cookbooks for financial services, including a `gl-reconciler` agent with `gl-recon`, `break-trace` and `audit-xls` skills | Apache-2.0 | GL-to-subledger reconciliation; full outer join on a shared key, break buckets, root-cause statements; reads data through MCP connectors; treats extracts as untrusted data. Focus is GL/subledger (asset classes, trades), not PSP payouts |
| [cxtx/finance-copilot-skills](https://github.com/cxtx/finance-copilot-skills) | `fcs-reconcile` skill with a Python engine, tests (unit, property, security, golden) | MIT | Staged two-sided matching: unique primary key with zero difference -> auto-matched; differences within tolerance only "suspected", never auto-confirmed; duplicates and data-quality issues routed aside; manifest. Documentation mainly in Chinese. Two-way, not provider/bank three-way |
| [openaccountant/skills](https://github.com/openaccountant/skills) | Instruction-only skills, e.g. `stripe-import`, `venmo-reconciler` | MIT | Imports Stripe charges, fees and refunds into the Open Accountant app; payouts are skipped because they appear in bank imports. No executable reconciliation engine in the repository |
| [loopfour/finance-skills](https://github.com/loopfour/finance-skills) | Instruction-only skills including `payment-reconciliation` | MIT | Good guardrails (no posting, no forced matches, preserve IDs). Match confidence is qualitative (exact/strong/probable/weak); matching is performed by the model, no deterministic engine |
| [adoptai/cpa-skills](https://github.com/adoptai/cpa-skills) | ~40 accounting skills, several with Python scripts (`bank-rec-review`, `three-way-match`, ...) | MIT | `bank-rec-review` independently recomputes a prepared bank reconciliation with `Decimal` and stresses subsequent-period clearance. Three-way match here means PO/receipt/invoice (procurement), not payments |
| [FoundrySoftHQ/agent-for-accounting](https://github.com/FoundrySoftHQ/agent-for-accounting) | TypeScript accounting agent with a bank-to-ledger `reconcile` tool and evals | MIT | Amount-and-date matching with tolerance, explicit handling of one-to-many "split" lines, validation against NaN. Amounts are represented as dollar `number` values |
| [recontrace.com](https://recontrace.com) | Commercial reconciliation product | proprietary | Excluded as a name by the brief. Not evaluated further |
| [opeblow/payout-forensic](https://github.com/opeblow/payout-forensic) | Hosted evidence-first investigation workspace for uploaded payout records (created 2026-11-26) | MIT | Imports CSVs, preserves provenance, flags possible duplicate payouts. Its description states it does not perform a complete payout-ledger reconciliation. Found during naming checks |
| Stripe built-in reconciliation ([docs](https://docs.stripe.com/reconciliation)) | Provider feature | proprietary | Matches payouts to bank deposits for eligible accounts; the payout reconciliation report itemises what each automatic payout contains |

A general web search for an open-source three-way (sales -> PSP -> bank) payout reconciliation engine
returned provider documentation and commercial products, not an open-source engine. That is a
limited search, not proof that none exists.

## What already exists and works

- Safe-agent guardrails (no posting, untrusted data, no forced matches) are common across the skill
  collections.
- Two-way deterministic matching with conservative auto-confirmation exists (cxtx `fcs-reconcile`).
- Independent recomputation of a prepared reconciliation exists (adoptai `bank-rec-review`).
- GL/subledger break classification and root-cause statements exist (anthropics `gl-reconciler`).
- Providers document their own payout composition (Stripe payout reconciliation report, Adyen
  settlement details report with batch numbers).

## Gaps observed

1. **Three layers in one bridge.** The projects examined reconcile two sides. None of them, in the
   snapshot read, ties internal sales to provider events, provider events to settlement batches and
   payouts, and payouts to bank lines in one quantified bridge.
2. **Explaining the difference.** Outputs are mostly match tables and exception lists. A bridge in
   which each line is an evidenced explanation of part of the difference, with confirmed and
   unconfirmed parts separated, was not found.
3. **Stopping on ambiguity.** Most tools normalise dates and amounts with fixed assumptions; stopping
   to ask about `01/03/2026` or `1,234` was not observed.
4. **Arabic inputs and three-decimal currencies.** Arabic headers, Arabic-Indic digits and KWD/BHD
   precision were not covered by the examples and tests examined.
5. **Hypothetical scenarios** kept apart from confirmed totals were not observed.

## Product decisions taken from this research

| Decision | Because |
|---|---|
| Keep the cxtx-style rule "auto-confirm only unique, exact matches" and extend it to all layers | It is the right conservative default; amount-only matches become *supported*, never *confirmed* |
| Build a deterministic engine instead of instruction-only skills | Instruction-only skills ask the model to do arithmetic it cannot guarantee |
| Bridge from internal total to bank total with evidence statuses | Addresses gap 1 and 2 |
| Clarification requests with exit code 3 | Addresses gap 3 |
| Arabic headers, Arabic-Indic digits, ISO 4217 exponents | Addresses gap 4 and the Saudi/Gulf audience |
| Do not duplicate GL/subledger or procurement three-way match | Already covered by other projects; out of scope |
| Use the engine name SettleTrail, not PayoutForensics | `opeblow/payout-forensic` has a near-identical name and concept |

## Naming checks

| Name | Result (2026-12-09) |
|---|---|
| ReconTrace | Excluded by the brief (existing product at recontrace.com) |
| PayoutForensics | Material conflict: `opeblow/payout-forensic` on GitHub (same idea, near-identical name) |
| SettleTrail | No matches found on GitHub, PyPI or in a web search |

These checks are searches, not trademark or legal clearance.

## Uncertainties

- Repositories were read at a single point in time.
- Commercial reconciliation products were not tested; their capabilities were not compared.
- No claim is made that SettleTrail is unique or better; the comparison is about scope.
