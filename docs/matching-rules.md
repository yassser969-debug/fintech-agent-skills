# Matching rules

Rule set version `2026.12-r1` (recorded in each manifest). Rules are applied in the order below.
Once an event is consumed by a match or an exception it is not considered again; a second consumption
raises an error and invalidates the run.

## Order of evaluation

| Step | Rule | Applies to | Condition | Outcome |
|---|---|---|---|---|
| 0 | DQ-DUP | each source | Same record ID, or same transaction reference + type, with identical amount, currency, fee, date | Lowest row kept; copies excluded as `duplicate_record` (confirmed). Bank duplicates are only grouped by record ID |
| 0 | DQ-DUP | internal | Different record IDs but the same transaction reference, type, amount, currency, fee and date | Later rows excluded as `possible_duplicate` (supported): a probable double booking |
| 0 | DQ-CONFLICT | each source | Same record ID or transaction reference, values differ | Every record excluded from matching as `conflicting_records` (ambiguous). Conflicting payout or payout-failure rows have no bridge effect; their settlement group is reported as not paid out (ambiguous) |
| 1 | R1 | internal <-> provider | Same transaction reference, event type and currency; one record on each side | Equal amounts: confirmed match. Otherwise R8 / amount mismatch / rounding |
| 2 | R4 | internal <-> provider | Same order reference, event type and currency | As R1, including groups (R6/R7). If both sides carry **different** transaction references: never confirmed; `reference_conflict` (ambiguous), supported match only when totals agree |
| 2 | R6 | one-to-many | One record on one side, several on the other, same reference, equal totals | Confirmed match |
| 2 | R7 | many-to-one | Several records on one side, one on the other, same reference, equal totals | Confirmed match |
| 2 | R1/R4 group | many-to-many | Several records on both sides share a reference | Equal totals: group match, **supported** (`group_match`); otherwise an amount difference |
| 2 | R8 | partial settlement | Reference-linked sale, provider total positive but below internal total | `partial_settlement` (supported) |
| - | cross-currency | any | Reference links records in different currencies | Never matched: `currency_mismatch` (insufficient evidence), one per record, each in its own currency bridge |
| 3 | R5 | internal <-> provider | Same type, currency and amount; dates within `match_window_days`; the pair are each other's only candidate; records whose transaction or order references contradict each other are never candidates | Match with status **supported**, plus a `candidate_match` review item. Never confirmed |
| 3 | R10 | internal <-> provider | More than one plausible candidate | Every record in the group becomes `ambiguous_match`; alternatives listed |
| 4 | timing / unmatched | remaining records | See methodology section 8 | `settlement_timing`, `missing_provider_record`, `missing_internal_record`, `refund_missing_internal`, `chargeback` |
| 5 | FEE | matched pairs | Internal records carry a recorded fee | Recorded part to `fees_as_recorded`; difference to `fee_difference`. Both take the status of the match (confirmed only for reference matches) |
| 5 | R9 | provider | `original_ref` equals the transaction reference, record ID or order reference of an earlier event | Evidence-graph link (`refund_of`, `chargeback_of`, `reversal_of`) |
| 6 | R2 | provider | Events grouped by batch reference (else payout reference); payout tied by batch or payout reference to exactly one group | Group net vs payouts; `settled_not_paid_out`, `partial_payout`, `batch_payout_difference`, `payout_without_settlement_detail` |
| 6 | R9 | provider | `payout_failure` rows (same currency) with the payout reference of a payout | Failures equal to the payout: `failed_payout` (confirmed), payout not expected in the bank. Smaller: only the returned amount is `failed_payout`; the remainder is still expected in the bank. Larger: `payout_failure_difference` (insufficient evidence) |
| 7 | R3 | payout <-> bank | Payout reference (3+ characters) equals a whole token of the bank description or record ID; references containing `/`, `.` or spaces must appear as a whole phrase (no letter, digit, `_` or `-` directly before or after) | One-to-one, split deposit (one-to-many) and combined deposit (many-to-one); equal totals confirmed, otherwise difference |
| 8 | R5 / R10 | payout <-> bank | Same currency and amount; bank date from `payout date - window` to `payout date + payout_lag + window`; mutually unique | Supported match, or ambiguous |
| 9 | timing / unmatched | remaining payouts and bank lines | | `payout_in_transit`, `payout_not_received`, `unmatched_bank_line` |

## Why this order

Identifiers come before amounts because an identifier is evidence of identity and an amount is not.
Two SAR 250.00 sales on the same day are indistinguishable by amount; a transaction reference is not.
Amount-based matches are therefore always *supported*, never *confirmed*, and are only made when the
candidate pair is mutually unique.

One-to-many and many-to-one matches require a shared reference. SettleTrail does not try subsets of
amounts to find a combination that sums to a deposit: the search grows combinatorially and, with
many similar amounts, finds coincidental solutions.

## Complexity and limits

| Stage | Approach | Cost |
|---|---|---|
| Duplicate detection | hash grouping by key | O(n) |
| Reference matching | dictionary join on (type, reference) | O(n) |
| Amount candidates | buckets by (type, currency, amount); window scan inside a bucket, capped at `max_candidates` per record | O(n x k), k <= max_candidates |
| Ambiguity groups | union-find over candidate edges | near-linear |
| Payout reference search | token sets per bank line | O(payouts x bank lines) |

A record whose candidate list exceeds `max_candidates` is never auto-matched. Input size is bounded by
`max_file_mb` (default 50) and `max_rows` (default 500,000). If more than `max_error_row_share`
(default 20%) of a source's rows are rejected as invalid, the run is marked INVALID; if every row is
rejected, the run stops with an error.

## Failure modes to be aware of

- **Reused references.** If a provider reuses an order reference for different payments, R4 may link
  them; totals must still agree for a confirmed match, otherwise an exception is raised.
- **Short payout references** (fewer than 3 characters) are ignored for R3.
- **Bank text without payout references** leaves only amount-based (supported) matching.
- **Internal rows with one transaction reference and different amounts** and no record ID are treated
  as conflicting; give each line a record ID to have them matched as a group.
- **Merchants are not partitioned.** References must be unique across merchant accounts in one run.
- **Date windows** use the event date (transaction date, then value date, then settlement date).

## Proposing a new rule

1. Open a "Financial edge case" issue with a synthetic example and the expected classification.
2. Describe the evidence that justifies the status you propose.
3. Add a synthetic profile or test that fails without the rule.
4. Implement it in `engine.py`, add a bridge category and label in `analysis.py`, document it here and
   in `docs/financial-methodology.md`, and bump `RULESET_VERSION`.
5. A rule that can produce a *confirmed* result needs a test showing it creates no false confirmations
   on the adversarial profile.
