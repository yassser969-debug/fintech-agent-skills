# Security, privacy and dependency review (v0.1.0)

Performed on 2026-12-09 before release.

## Dependencies

| Package | Version tested | Role | Licence |
|---|---|---|---|
| openpyxl | 3.1.5 | runtime (XLSX read/write) | MIT |
| et_xmlfile | 2.0.0 | runtime (via openpyxl) | MIT |
| pytest | 8.x | development | MIT |
| hypothesis | 6.x | development | MPL-2.0 (test-only, not distributed) |
| skills-ref | 0.1.1 | CI skill validation | Apache-2.0 |

All licences are compatible with releasing SettleTrail under MIT. No third-party code is vendored.

## Vulnerability audit
`pip-audit 2.10.1` against a clean virtual environment containing only SettleTrail and its runtime
dependencies: **no known vulnerabilities found** (SettleTrail itself is not on PyPI and was skipped).
The development environment was also audited with no findings. The audit runs in CI on every push.
An audit only covers published advisories at the time it runs.

## Threats considered

| Threat | Mitigation | Test |
|---|---|---|
| Spreadsheet formula injection in outputs | Prefix `'` on text starting with `= + - @ \t \r`; workpaper has no formulas | `test_security.py` |
| HTML/script injection in the report | All values escaped; no external resources | `test_security.py` |
| Prompt injection in file content | Skill states that cell text is data; engine does not interpret text | `test_security.py` (instruction text has no effect) |
| Oversized or hostile files | Size and row limits; UTF-8 and NUL checks; openpyxl read-only, values only | `test_intake.py` |
| Silent data corruption from guessing | Clarification requests on ambiguity | `test_intake.py`, `test_cli.py` |
| Modification of input files | Hash before and after each run | `test_security.py` |
| Network exfiltration / telemetry | No network, subprocess or eval in the engine (checked by a test) | `test_security.py` |
| Sensitive data in logs | CLI prints totals and counts; a clarification message quotes at most one example value | review |
| Unsafe output location | Outputs go only to the directory the user passes | review |
| Secrets in the repository | Repository scanned for tokens, keys, personal paths and e-mail addresses before publishing | manual scan |

## Independent pre-release review
Two independent review passes (financial methodology; software and security) were run with
reproductions on synthetic data before release. Findings and their resolution:

| Finding | Severity | Resolution |
|---|---|---|
| Conflicting payout rows crashed the run (and would have double counted) | major | Fixed; payout-layer conflicts have no bridge effect |
| Partial payout failure booked as a full failure | major | Fixed; only the returned amount is removed |
| Double booking with distinct record IDs reported as partial settlement | major | Fixed; `possible_duplicate` (supported) |
| Fee returned on a refund produced mis-signed fee lines | major | Fixed; recorded fee signed by event type |
| Confirmed fee difference on an amount-only match | major | Fixed; fee lines take the match status |
| Matches despite contradicting references (R5, R4) | major | Fixed; excluded from R5, `reference_conflict` for R4 |
| Many-to-many on one reference reported as missing records | major | Fixed; group totals compared (`group_match`) |
| Payout references with `/`, `.` or spaces never matched | minor | Fixed; whole-phrase matching |
| Rows with extra cells silently misread | major | Fixed; `ragged_row` error |
| Source with every row excluded reported VALID | major | Fixed; error, plus INVALID above `max_error_row_share` |
| Stale outputs left after a failed or stopped run | major | Fixed; earlier outputs removed at the start and on failure |
| Tracebacks on hostile inputs (huge cells, control characters, chartsheets, bad `--out`) | major | Fixed; clean `error:` messages |
| Usage errors exited with code 2 (reserved for INVALID) | major | Fixed; exit 1 |
| SKILL used a relative script path | major | Fixed; absolute `SKILL_DIR` path |
| Non-UTF-8 console crashed `validate` on Arabic text | major | Fixed; UTF-8 output streams |
| Silent rounding of amounts beyond Decimal precision | minor | Fixed; range limit and exact scaling |
| Smaller documentation mismatches and input validation gaps | minor | Fixed |

Each finding has a regression test in `tests/test_review_regressions.py`.

## Residual risks
- Host AI agents may send conversation content to their providers; this depends on the agent's
  configuration, not on SettleTrail.
- openpyxl parses XML from user files; it is used in read-only mode and kept up to date, but parser
  vulnerabilities in dependencies remain possible.
- Outputs contain the financial data from the inputs; store them as carefully as the inputs.
