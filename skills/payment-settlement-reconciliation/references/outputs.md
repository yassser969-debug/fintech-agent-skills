# Output files (agent reference)

| File | Contents |
|---|---|
| `summary.json` | Totals per currency, metrics, exception counts by status, data-quality counts, invariants, scenario info |
| `bridge.csv` | Per currency: start (internal total), one line per (category, status), end (bank total); positive and negative items in separate columns |
| `exceptions.json` / `.csv` | Exception ID, category, evidence status, currency, signed amount, record IDs, rule, explanation, calculation, review action, evidence needed, alternatives, source rows |
| `matches.csv` | Match ID, layer, rule, kind, status, record IDs, totals |
| `events.csv` | Every normalised event with provenance (file, sheet, row) and its outcome |
| `unmatched_records.csv` | Events not in a confirmed match |
| `review_queue.csv` | Ranked actionable exceptions with score and the reason for the score |
| `evidence_gaps.json` | Investigation questions, evidence needed, possibly related items (never applied automatically) |
| `data_quality.json` / `.csv` | Issues by severity, excluded rows, resolved intake settings |
| `evidence_graph.json` | Nodes (events, groups, matches, exceptions, bridge lines) and edges (matched_in, member_of_batch, paid_out_by, refund_of, chargeback_of, reversal_of, evidence_for, contributes_to) |
| `manifest.json` | `reproducible` section (versions, input SHA-256, config fingerprint, rules, invariants, content fingerprint) and `volatile` section (timestamp, platform); output hashes |
| `workpaper.xlsx` | Executive Summary, Reconciliation Bridge, Matched Records, Unmatched Records, Exceptions, Evidence Ledger, Review Queue, Data Quality, Investigation Scenarios, Run Information |
| `report.html` | Self-contained local report (no external resources) |

Amounts in JSON exception and bridge records are in minor units (`*_minor`) with a decimal `amount`
string where shown. Text cells starting with `= + - @` are prefixed with `'` in CSV/XLSX.

To trace a bridge line back to source rows: take its `exception_ids` (or `event_ids`) and look them
up in `exceptions.json` -> `record_ids` -> `events.csv` (file and row).
