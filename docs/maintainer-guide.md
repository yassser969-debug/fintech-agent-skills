# Maintainer learning guide

A guide to understanding, explaining and maintaining SettleTrail. It assumes finance knowledge and
introduces the software step by step. Code references point to `src/settletrail/`.

## 1. What reconciliation means here

Reconciliation compares two or more records of the same economic activity and accounts for every
difference. SettleTrail reconciles three records of card or wallet payments:

- **Internal records** - what the business believes it sold and refunded.
- **Provider settlement report** - what the PSP says happened to that money: captured, refunded,
  charged back, charged fees, held in reserve, grouped into settlement batches and paid out.
- **Bank statement** - what reached the bank.

## 2. How payment settlement works (simplified)

1. A customer pays; the card is **authorised** (funds reserved, nothing settled yet).
2. The merchant **captures**; the PSP records a sale in the merchant balance.
3. The PSP deducts **fees**, and later **refunds**, **chargebacks** and **reserve** holds.
4. Periodically the PSP groups balance movements into a **settlement batch** and sends a **payout**.
5. The bank credits the payout, often one or two days later, sometimes **split** or **combined**.
6. A payout can **fail** (wrong account details); the funds return to the PSP balance and are retried.

Each step can make the bank amount differ from the sales amount.

## 3. Worked example: the demo

`settletrail demo` generates 60+ fictitious SAR orders (seed 7) and reconciles them. The bridge:

| Line | Status | SAR |
|---|---|---|
| Internal records total | | 69,232.43 |
| Duplicate records excluded | confirmed | -1,648.93 |
| Internal sales not yet settled | supported | -3,017.25 |
| Internal records with no provider record | unexplained | -1,075.44 |
| Amount differences on reference-linked records | unexplained | +5.00 |
| Partially settled transactions | supported | -200.00 |
| Matched on amount and date only | supported | 0.00 |
| Provider sales with no internal record | supported | +123.00 |
| Provider refunds missing internally | confirmed | -200.79 |
| Chargebacks | confirmed | -564.35 |
| Fees as recorded internally | confirmed | -1,623.57 |
| Fees above recorded fees | confirmed | -1.50 |
| Fees with no internal record | confirmed | -43.69 |
| Payouts in transit | supported | -910.02 |
| Payouts partly received | supported | -25.00 |
| Bank lines with no payout | unexplained | +412.00 |
| **Bank total** | | **60,461.89** |

Check it yourself: add the lines to 69,232.43 and you get 60,461.89. The net difference is
-8,770.54. Of that, -4,082.83 is explained by confirmed evidence (duplicates, refunds, chargebacks,
fees) and -4,687.71 is not confirmed. The **gross** unresolved exposure is 5,767.71: the absolute
values of the non-confirmed items, because +412.00 and -1,075.44 should not cancel in a risk view.

The top of the review queue is the SAR 1,075.44 sale with no provider record: score 17 = impact 3 x 3
+ evidence 3 x 2 + age 2 x 1. The engine's next step is to search the provider dashboard for that
transaction reference.

## 4. Matching versus investigation

Matching answers "which records correspond?". Investigation answers "what explains the difference,
and how well is it supported?". SettleTrail matches conservatively, and every record that is not
matched becomes an exception with an amount, a rule, an explanation, the calculation and the
evidence that would resolve it. Matched records contribute zero to the bridge; exceptions contribute
their signed amount. That is why the bridge always adds up when the engine is correct, and why a
failure of the identity is treated as a bug (exit code 2).

## 5. The formulas to know by heart

- `net = gross + fee` (fee negative) for provider rows.
- `internal total + sum(bridge lines) = bank total`, per currency.
- `signed net difference = bank - internal`; `not confirmed = net difference - confirmed explained`.
- `unresolved gross exposure = sum |non-confirmed exception amounts|`.
- Coverage ratios use absolute values; zero denominators give `n/a`.
- Review score: `3 x impact + 2 x evidence + 1 x age` with the default weights.
- Balance check: `opening + movements + payouts + payout failures = closing`.

## 6. How uncertainty is handled

- Ambiguous inputs stop the run (exit code 3) instead of being guessed.
- Amount-only matches are *supported*, never *confirmed*.
- If several counterparts are plausible, none is chosen; all are listed as alternatives.
- Missing information gives *insufficient evidence*, not a guess.
- Hypothetical scenarios are labelled and kept out of the baseline.

## 7. How financial accuracy is tested

- **Hand-computed examples** (`tests/test_engine.py`): small datasets whose expected bridge lines are
  worked out in comments, not produced by the code.
- **Ground truth** (`tests/test_synthetic.py`): the generator records which pairs truly belong
  together and which problems it injected; tests require zero false confirmations and full detection.
  Caveat: the generator and the engine were written by the same project, so this tests the
  specification, not real-world accuracy.
- **Properties** (`tests/test_properties.py`): for random inputs the bridge always balances, positive
  and negative parts add up, and reordering rows does not change the result.
- **Security and malformed input** tests, **CLI** tests in a subprocess, **skill** validation.

## 8. How the software is structured

Read in this order: `money.py` -> `model.py` -> `intake.py` -> `engine.py` -> `analysis.py` ->
`pipeline.py` -> `reports/` -> `cli.py`. See `docs/architecture.md`.

## 9. How the Agent Skill talks to the engine

The agent reads `SKILL.md`, runs `scripts/settletrail_run.py`, which finds the installed package (or
the repository's `src/`) and calls the CLI. The agent then reads `summary.json`, `bridge.csv`,
`exceptions.json` and `review_queue.csv` and explains them. It never computes totals itself.

## 10. Adding a financial rule

Follow "Proposing a new rule" in `docs/matching-rules.md`. In code: add the logic in `engine.py`
using `_match` or `_exception` (never append to lists directly, so consumption is checked), add the
category label and order in `analysis.py`, add a synthetic scenario in `synth.py` and a hand-computed
test, update the docs and bump `RULESET_VERSION`.

## 11. Investigating an incorrect result

1. Re-run with the same inputs; compare `manifest.json -> reproducible.content_fingerprint`.
2. Find the bridge line, take its exception IDs, open `exceptions.json`, follow `record_ids` to
   `events.csv` (file and row).
3. Check `data_quality.json -> resolved_settings`: was a sign or fee convention inferred differently
   from what you expected?
4. Reduce the case to a few synthetic rows and add it as a failing test before fixing.

## 12. Knowledge to build before discussing details professionally

- Provider report formats in depth (Stripe balance transactions and reporting categories, Adyen
  settlement details journal types), from their official docs.
- Card scheme basics: interchange, scheme fees, markup; dispute life cycle and deadlines.
- Accounting treatment of PSP clearing accounts and fee expense (not implemented here, but
  practitioners will ask).
- Python basics needed to read the code and run the tests (`pytest`).
- The limits in `docs/limitations.md`, so that you can state them first.

## 13. Contributing to future development

See `CONTRIBUTING.md` and `docs/roadmap.md`. Prefer small changes with a synthetic test. Ask for
synthetic examples, never real customer data.
