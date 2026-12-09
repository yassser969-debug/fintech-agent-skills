# Methodology (agent reference)

Condensed from `docs/financial-methodology.md` in the SettleTrail repository.

## Money
- Amounts are integers in the currency's minor unit (ISO 4217: SAR/EUR/USD 2, KWD/BHD/OMR 3, JPY/KRW 0).
- Parsing uses decimal arithmetic. Excess decimals are an error; nothing is rounded.
- No currency conversion. Records in different currencies are reconciled in separate bridges.

## Sign convention (merchant balance)
Positive = money towards the merchant: sale, chargeback reversal, refund reversal, reserve release,
payout failure (funds returned). Negative = money away: refund, chargeback, fee, reserve hold,
payout. Provider rows satisfy `net = gross + fee` (fee negative); the engine rejects rows where it
does not hold.

## The bridge (per currency)
```
internal records total
  + sum of bridge lines
  = bank total (in-scope lines)
```
Every event lands in exactly one place: a match (contributes 0), an exception (its signed amount),
or a fee/batch line. The identity is checked against independently summed file totals; if it fails,
the run is INVALID (exit code 2).

Line contributions (sign shows the effect on going from internal to bank):
| Item | Contribution |
|---|---|
| Internal record with no provider record / timing / duplicate / conflicting | - internal amount |
| Reference-linked amount difference | provider - internal |
| Provider-only sale, refund, chargeback, reversal, reserve, adjustment | + provider gross |
| Fees | + fee (negative) |
| Settlement group without payout, unbatched events | - group net |
| Payout differs from group net | payouts - group net |
| Payout without settlement detail | + payout amount |
| Failed, in-transit, unreceived or ambiguous payout | - payout amount |
| Payout vs bank difference | bank - payout |
| Bank line without payout | + bank amount |

## Metrics (per currency; ratios are null when the denominator is 0)
- **Transaction-count coverage** = internal records in confirmed matches / internal records.
- **Monetary coverage (confirmed)** = sum |internal amount| in confirmed matches / sum |internal amount|.
- **Explained discrepancy coverage** = sum |confirmed contributions| / sum |all contributions|.
- **Unresolved gross exposure** = sum |amount| of exceptions that are not confirmed.
- **Signed net difference** = bank total - internal total.
- **Confirmed explained** = sum of confirmed bridge lines; **not confirmed** = net difference - confirmed explained.

## Evidence statuses
| Status | Meaning |
|---|---|
| confirmed | Established by identifiable records (exact reference, explicit provider row) |
| supported_unconfirmed | Consistent evidence but no decisive link (amount/date-only match, timing, partial) |
| ambiguous | Several plausible counterparts; no decision made |
| insufficient_evidence | Needed information is absent (no batch reference, no FX rate) |
| unexplained | Records contradict each other or nothing explains the item |

## Balance check (optional, from config)
`opening + signed balance movements + payouts (negative) + payout failures = closing`.
