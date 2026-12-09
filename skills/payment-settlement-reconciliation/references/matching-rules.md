# Matching rules (agent reference)

Rules run in this order. An event is consumed by at most one match or exception.

| Rule | Layer | Logic | Result |
|---|---|---|---|
| DQ-DUP | each source | Same record ID or transaction reference with identical values (internal rows with different record IDs: `possible_duplicate`, supported) | Copy excluded, `duplicate_record` (confirmed) |
| DQ-CONFLICT | each source | Same record ID or transaction reference, different values | All excluded, `conflicting_records` (ambiguous) |
| R1 | internal-provider | Exact transaction reference, same type and currency, one record each side | Confirmed match if amounts equal |
| R4 | internal-provider | Exact order reference, same type and currency | As R1; never confirmed when transaction references differ (`reference_conflict`) |
| R6 / R7 | internal-provider, payout-bank | One-to-many / many-to-one on one reference with equal totals | Confirmed match |
| R8 | internal-provider | Reference-linked, provider total below internal total | `partial_settlement` (supported) |
| R5 | both | Equal amount, currency (and type), date in window, **mutually unique** | Supported match, never confirmed |
| R10 | both | Several plausible counterparts | `ambiguous_match` on every record, alternatives listed |
| R2 | provider | Events grouped by batch reference (or payout reference); payout tied by batch/payout reference | Group net compared with payout |
| R3 | payout-bank | Payout reference appears as a whole token (or whole phrase, if it contains `/`, `.` or spaces) in the bank text | Confirmed match if amounts equal |
| R9 | provider | Refund/chargeback/reversal linked to the original via `original_ref`; payout failures via payout reference | Links in evidence graph; `failed_payout` |

Never matched:
- records in different currencies (`currency_mismatch`, insufficient evidence);
- equal amounts with more than one plausible counterpart;
- payout references shorter than 3 characters (too likely to collide).

Bounded search: amount candidates are bucketed by (type, currency, amount), limited to
`max_candidates` per record, and grouped with union-find; no combinatorial subset search is done.
