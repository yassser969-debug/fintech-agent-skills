# Evidence model and output schemas

## Canonical event (schema version 1)

Every input row that passes validation becomes one immutable `Event`.

| Field | Required | Description |
|---|---|---|
| `event_id` | yes | `INT-`, `PSP-` or `BNK-` + six-digit file row number. Stable for the same file |
| `source` | yes | internal, provider, bank |
| `event_type` | yes | canonical type (see methodology) |
| `currency` | yes | ISO 4217 alphabetic code |
| `gross_minor` | yes | signed amount in minor units |
| `fee_minor`, `net_minor` | provider | `net = gross + fee`; derived value listed in `derived_fields` |
| `transaction_ref`, `order_ref`, `original_ref`, `batch_ref`, `payout_ref`, `source_record_id` | optional | as supplied; never invented |
| `merchant_id`, `account_id`, `description` | optional | as supplied |
| `transaction_date`, `value_date`, `settlement_date` | one date required | parsed dates |
| `provenance` | yes | file name, file SHA-256, sheet, row |

Rows failing validation do not become events. They are listed in `data_quality.json` with a code,
the row and the field.

Schema changes increment `SCHEMA_VERSION` (`model.py`). Output files carry a `schema` field such as
`settletrail.exceptions/1`; additive changes keep the version, breaking changes increment it.

## Exception record

| Field | Description |
|---|---|
| `exception_id` | `EXC-00001`, assigned in deterministic order |
| `category` | e.g. `fee_difference`, `payout_not_received` |
| `status` | evidence status |
| `currency`, `amount_minor`, `amount` | signed effect on the bridge (internal -> bank) |
| `record_ids` | events the finding rests on |
| `sources` | `file:row` for each record |
| `dates` | event date for each record |
| `rule` | rule identifier |
| `explanation` | plain-language statement built from the records |
| `calculation` | arithmetic that reproduces the amount |
| `alternatives` | other plausible counterparts (ambiguous items) |
| `review_action`, `evidence_needed` | what a reviewer should obtain or check |
| `requires_action`, `resolution_status` | whether it enters the review queue; `open` in 0.1.0 |

## Evidence graph (`evidence_graph.json`)

A node/edge list, small enough to inspect in a text editor and loadable into any graph tool.

| Node kind | Example id |
|---|---|
| `internal_event`, `provider_event`, `bank_event` | `PSP-000014` |
| `settlement_group` | `batch:B-20260305-SAR` |
| `match` | `MAT-00012` |
| `exception` | `EXC-00004` |
| `bridge_line` | `BRIDGE:SAR:fee_difference:confirmed` |

| Edge relation | Meaning |
|---|---|
| `matched_in` | event -> match |
| `matched:R1` ... | direct link between matched events |
| `linked:R1` ... | reference link between events whose amounts differ |
| `member_of_batch`, `paid_out_by` | provider event -> group -> payout |
| `refund_of`, `chargeback_of`, `reversal_of`, `failure_of`, `duplicate_of` | event -> original event |
| `evidence_for` | event -> exception |
| `contributes_to` | exception (or fee/batch event) -> bridge line |

`settletrail.analysis.trace(graph, node_id)` returns every source event behind a bridge line or
exception. No graph database is needed: a run produces a few nodes per input row.

## Run manifest (`manifest.json`)

- `reproducible`: engine, methodology, rule-set and schema versions; `as_of`; configuration
  fingerprint (SHA-256 of canonical JSON); per input: file name, SHA-256, rows read, events, excluded
  rows, resolved intake settings; rules; invariant results; `valid`; **content fingerprint**
  (SHA-256 of matches, exceptions, bridge, totals and invariants).
- `volatile`: generation timestamp, Python version, platform. Kept apart so that identical inputs give
  an identical `reproducible` section.
- `outputs`: SHA-256 of deterministic output files (the XLSX and HTML embed the timestamp and are
  excluded).

Nothing in the manifest is transmitted anywhere. SettleTrail has no network code.

## Invariants (checked on every run)

| # | Invariant | Where |
|---|---|---|
| 1 | No event consumed by more than one match or exception | engine (raises), re-checked in manifest |
| 2 | No confirmed exception without source records | engine |
| 3 | Every match is single-currency | engine |
| 4 | Bridge identity per currency against independent totals | engine |
| 5 | Every valid event is classified | engine |
| 6 | Only documented evidence statuses are used | engine |
| 7 | Input files unchanged (hash before and after) | pipeline |
| 8 | Every excluded row has a reported validation issue | pipeline |

Tests additionally check: positive and negative items remain visible on every line; scenarios do not
change the baseline; repeated runs and reordered rows give the same financial result; unresolved
items are never dropped. A failed runtime invariant sets `valid: false`, marks every report INVALID
and makes the CLI exit with code 2.

## Scenarios

A scenario re-runs the full pipeline with stated assumptions (records excluded, configuration
overrides, extra files) and compares bridge lines and exposure with the baseline. Outputs are labelled
`HYPOTHETICAL - analyst scenario, not a confirmed finding`, written to a separate folder, and never
modify the baseline outputs or inputs. Unknown record IDs in a scenario are rejected.
