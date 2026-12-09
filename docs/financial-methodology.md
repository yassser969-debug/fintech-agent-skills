# Financial methodology

Methodology version **1.0** (SettleTrail 0.1.0). The version is recorded in every run manifest; any
change to a formula, sign rule or classification increments it and is listed in `CHANGELOG.md`.

This document explains what SettleTrail calculates and why. It is not accounting or audit guidance
and does not claim conformity with any accounting standard or regulation.

## 1. The problem being reconciled

A merchant sells through a payment service provider (PSP). Three records describe the same money:

```
internal records            provider settlement report                 bank statement
(orders, sales, refunds) -> (sales, fees, refunds, chargebacks,   ->   (deposits)
                              reserves, adjustments, payouts)
```

The bank deposit rarely equals the sales total. Fees are deducted before payout; refunds and
chargebacks are netted; reserves hold funds back; payouts batch many days of activity; some payouts
fail and are retried; some sales settle after the period ends. A reconciliation that only reports
"matched / unmatched" leaves the analyst with the real question: **what happened to the difference,
and how sure are we?**

SettleTrail answers it with a per-currency **bridge** from the internal total to the bank total in
which every line is tied to source rows and carries an evidence status.

## 2. Event definitions

| Event | Source | Meaning | Sign (merchant balance) |
|---|---|---|---|
| authorisation | any | Funds reserved on the card; not settled | excluded (non-settling) |
| capture / sale | internal, provider | Payment captured and settled to the merchant balance | + |
| refund | internal, provider | Money returned to the customer | - |
| chargeback | provider | Funds withdrawn because of a dispute | - |
| chargeback reversal | provider | Dispute decided for the merchant; funds returned | + |
| refund reversal / failure | provider | A refund that failed; funds returned to the balance | + |
| fee | provider | Processing fee as a separate row | - |
| adjustment | provider | Provider correction of either sign | as reported |
| reserve hold | provider | Funds withheld into a rolling or fixed reserve | - |
| reserve release | provider | Reserve funds released to the balance | + |
| payout | provider | Transfer from the provider balance to the bank | - |
| payout failure | provider | The bank rejected a payout; funds returned to the balance | + |
| bank credit / debit | bank | Money in / out of the bank account | + / - |

Provider vocabularies differ. Stripe groups balance transactions into reporting categories and
links them to payouts through `automatic_payout_id`; Adyen's settlement details report uses a
`Type` column (for example `Settled`, `Refunded`, `Chargeback`, `ChargebackReversed`, `Fee`,
`MerchantPayout`) and a `Batch Number`. SettleTrail maps such labels to the canonical types above
(`DEFAULT_TYPE_LABELS` in `intake.py`, extendable in configuration). It does **not** assume every
provider uses the same convention: sign and fee conventions are detected only when the data proves
them, otherwise the run stops and asks.

## 3. Money representation

- Every amount is parsed with decimal arithmetic and stored as an **integer number of minor units**
  (fils, cents, halalas, yen).
- The exponent comes from ISO 4217 (maintained by SIX): 2 for SAR, AED, EUR, USD, GBP; 3 for KWD,
  BHD, OMR, JOD, TND, LYD, IQD; 0 for JPY, KRW, CLP, ISK. Others can be added in configuration.
- An amount with more decimals than the currency allows is rejected for that row. **Nothing is
  rounded.** A tolerance for rounding differences exists but is 0 by default; when set, differences
  within it are reported as `rounding_difference` (supported, not confirmed), never removed.
- Binary floating point is never the authoritative representation. Numeric cells read from Excel are
  converted through their shortest decimal representation (`repr`) and then validated.
- **No currency conversion.** Each currency is reconciled separately. Records linked by a reference
  but in different currencies become `currency_mismatch` with status *insufficient evidence* until a
  documented rate, source and date are provided (conversion itself is on the roadmap, not in 0.1.0).

## 4. Sign and fee conventions

Canonical convention: **merchant balance perspective**, as in the table above.

The internal `recorded fee` column holds the fee as a magnitude. It is a cost on sales and
chargebacks and a fee returned on refunds, as provider reports show it. If your provider charges a fee
on refunds, leave the recorded fee empty on refund rows; the provider's fee is then reported in the
"fees deducted by the provider" line.

For provider rows: `net = gross + fee`, with the fee negative. When a file shows fees as positive
deductions (`net = gross - fee`), the convention is detected only if every row that fits one reading
fits the same one; rows that fit neither are reported as `conflicting_amounts` and excluded. If no
row decides it, the run stops with a clarification request (`fee_sign`).

Some exports show refunds as positive numbers with a type column ("absolute" convention). If all
amounts are positive, signs are taken from the event type; if negative values appear for
negative-type events, the file is treated as signed; mixed evidence stops the run (`sign_convention`).

## 5. The reconciliation bridge

For each currency:

```
internal records total  +  sum(bridge lines)  =  bank total (in-scope lines)
```

Each valid event is classified exactly once:

1. part of a **match** - contributes 0 (its counterpart carries the same value);
2. part of an **exception** - contributes the exception's signed amount;
3. carried in a **fee** or **settlement-group** line.

| Line | Contribution | Typical status |
|---|---|---|
| Duplicate internal record excluded | - amount of the copy | confirmed |
| Probable double booking (different record IDs) | - amount of the later row | supported |
| Conflicting internal records | - amount of each record | ambiguous |
| Internal sale not yet settled (inside settlement lag) | - internal amount | supported |
| Internal record with no provider record | - internal amount | unexplained |
| Amount difference on a reference-linked pair | provider - internal | unexplained |
| Partial settlement | provider - internal (negative) | supported |
| Provider sale with no internal record | + provider gross | supported |
| Provider refund missing internally | + provider gross (negative) | confirmed |
| Chargeback, chargeback reversal, refund reversal | + provider gross | confirmed |
| Fees as recorded internally | + recorded fee (signed: cost on sales, returned on refunds) | status of the match |
| Fee difference | provider fee - recorded fee | status of the match |
| Fees with no internal record of the fee | + provider fee | confirmed |
| Reserve hold / release, adjustment | + provider gross | confirmed / supported |
| Provider events without batch or payout reference | - their net | insufficient evidence |
| Settlement group with no payout | - group net | supported |
| Payout differs from group net | payouts - group net | unexplained / supported |
| Payout without settlement detail | + payout amount | insufficient evidence |
| Failed payout (fully or partly) | - amount returned by the failure rows | confirmed |
| Payout failure larger than the payout | - payout amount | insufficient evidence |
| Payout in transit (inside payout lag) | - payout amount | supported |
| Payout not found in bank | - payout amount | unexplained |
| Payout partly received / differs from bank | bank - payout | supported / unexplained |
| Bank line with no payout | + bank amount | unexplained |

The bridge identity is checked against totals summed **independently** from the input files. If it
does not hold, the run is marked INVALID (exit code 2) and every report says so.

Why "internal -> bank" rather than "expected payout -> bank"? Because the analyst's question usually
starts from recorded sales. The provider layer (fees, refunds, reserves, batches) sits in between and
each of its effects becomes a visible line. A balanced bridge does **not** mean every record is
correct: two errors can offset. That is why positive and negative items are always kept apart
(`positive_minor` and `negative_minor` on every line) and why gross exposure is reported separately
from the net difference.

## 6. Settlement groups and payouts

The expected payout of a settlement group is computed only from events explicitly associated with
it: provider events sharing a `batch_ref`, or, if there is no batch reference, a `payout_ref`. A
payout row is tied to a group only when its batch or payout reference points to exactly one group.
Events with neither reference are never pulled into a group by date; they are reported as
*insufficient evidence*. This prevents mixing settlement periods.

## 7. Optional balance-movement check

When opening and closing provider balances are configured:

```
opening balance + signed balance movements + payouts (negative) + payout failures = closing balance
```

This is the relationship described in the brief as "opening + movements - payouts = closing", with
payouts carried as negative movements. The result is reported in `summary.json` and is independent of
matching.

## 8. Timing

- `settlement_lag_days` (default 3): an unmatched internal sale dated after `as_of - lag` is
  classified as `settlement_timing` (supported), older ones as `missing_provider_record` (unexplained).
- `payout_lag_days` (default 3): an unmatched payout dated after `as_of - lag` is `payout_in_transit`,
  older ones `payout_not_received`.
- `as_of` defaults to the latest date in the data; set it explicitly for period-end work.

These defaults are illustrative. Real settlement schedules vary by provider and contract (for
example, Moyasar documents twice-weekly settlement that can vary by agreement); set the lags to the
contractual values.

## 9. Evidence statuses

| Status | Used when | Counted as explained? |
|---|---|---|
| confirmed | Identifiable records establish the fact (exact reference, explicit provider row) | yes |
| supported_unconfirmed | Records are consistent with the explanation but do not prove it | no |
| ambiguous | Several plausible explanations; none selected | no |
| insufficient_evidence | Information needed to decide is absent | no |
| unexplained | Records contradict each other, or nothing explains the item | no |

No numeric "confidence" is attached. The statuses are categorical and each rule's status is fixed
and documented in `docs/matching-rules.md`.

## 10. Metrics

All metrics are per currency. A ratio whose denominator is zero is reported as `null` (`n/a`), not 0
or 100%.

| Metric | Formula |
|---|---|
| Transaction-count coverage | internal records in confirmed transaction matches / internal records |
| Monetary coverage (confirmed) | sum of |amount| of internal records in confirmed matches / sum of |amount| of internal records |
| Monetary coverage incl. supported | as above, adding records in supported (R5) matches |
| Explained discrepancy coverage | sum of |confirmed bridge contributions| / sum of |all bridge contributions| |
| Signed net difference | bank total - internal total |
| Confirmed explained | sum of confirmed bridge lines (signed) |
| Not confirmed | signed net difference - confirmed explained |
| Unresolved gross exposure | sum of |amount| over exceptions that are not confirmed |

Absolute values are used in coverage denominators so that refunds do not cancel sales.

## 11. Review priority

```
score = weight_impact x impact_points + weight_status x status_points + weight_age x age_points
impact_points: |amount| / materiality >= 1 -> 3, >= 0.5 -> 2, >= 0.1 -> 1, else 0
status_points: unexplained 3, ambiguous 2, insufficient_evidence 2, supported_unconfirmed 1, confirmed 0
age_points:    age >= 4 x threshold -> 3, >= 2x -> 2, >= 1x -> 1, else 0
```

Weights, materiality (globally or per currency) and the age threshold are configurable. Every queue
item states the points behind its score. The score orders work; it is not a probability.

## 12. What the methodology deliberately does not do

- It does not infer a match from equal amounts when more than one counterpart is plausible.
- It does not search for subsets of transactions that sum to a deposit (combinatorial and prone to
  coincidental matches); one-to-many and many-to-one links require a shared reference.
- It does not create balancing entries, write-offs or journal entries.
- It does not classify anything as fraud. A discrepancy is a reason to investigate.
