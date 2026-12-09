# Inputs and configuration (agent reference)

## Files
CSV (UTF-8, delimiter `,` `;` tab or `|` detected) or XLSX (choose the sheet if there are several).
Headers are matched case-insensitively in English or Arabic; Arabic-Indic digits and separators are
accepted. Templates: `assets/*-template.csv`.

| Field | Internal | Provider | Bank | Example headers |
|---|---|---|---|---|
| event type | required | required | from sign | type, transaction type, reporting category, نوع العملية |
| amount | required | required (gross) | required (amount or credit/debit) | amount, gross, المبلغ |
| date | required | required | required | date, created, booking date, التاريخ |
| currency | column or config | column or config | column or config | currency, العملة |
| transaction reference | recommended | recommended | - | transaction id, psp reference, رقم العملية |
| order reference | recommended | recommended | - | order id, merchant reference, رقم الطلب |
| original reference | refunds | refunds, chargebacks, reversals | - | original ref, المرجع الأصلي |
| fee / net | recorded fee | fee and/or net | - | fee, net, الرسوم, الصافي |
| batch / payout ref | - | recommended | - | batch, payout id, رقم الدفعة, رقم التحويل |
| description | - | - | recommended (holds payout ref) | description, narrative, البيان |

Recognised provider types include sale/charge/payment, refund, chargeback/dispute, chargeback
reversal, fee, adjustment, reserve hold/release, payout, payout failure. Authorisations, pending and
void rows are excluded as non-settling. Map other labels in config.

The internal **recorded fee** is a magnitude: a cost on sales and chargebacks, a fee returned on
refunds. Leave it empty on refund rows if the provider charges a fee for refunds.

Rows with more cells than the header are excluded (`ragged_row`). If more than `max_error_row_share`
(default 20%) of a source's rows are rejected, the run is INVALID (exit 2); if all are, it stops with
exit 1. Report this to the user rather than lowering the threshold yourself.

## Clarifications (exit code 3)
`clarification.json` contains `source`, `field`, `question` and `options`. Record the user's answer:

| field | config key (under `[sources.<source>]`) |
|---|---|
| amount columns (gross, fee, net, ...) | `decimal_separator = "."` or `","` |
| transaction_date / settlement_date / value_date | `date_format = "%d/%m/%Y"` (Python strptime) |
| sign_convention | `sign_convention = "signed"` or `"absolute"` |
| fee_sign | `fee_sign = "signed"` or `"positive_deduction"` |
| sheet | `sheet = "<name>"` |
| delimiter | `delimiter = ";"` |
| currency | `currency = "SAR"` |
| a column mapping | `[sources.<source>.columns]` `order_ref = "Your header"` |

Unknown config keys are rejected. See `assets/settletrail.toml` for every option.
