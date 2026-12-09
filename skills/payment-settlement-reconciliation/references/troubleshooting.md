# Troubleshooting (agent reference)

| Symptom | Cause | Action |
|---|---|---|
| "SettleTrail engine not found" | Package not installed and no repository checkout | Show the printed install command to the user |
| Exit 3, `transaction_date` | Day/month order cannot be inferred | Ask the user which format; set `date_format` |
| Exit 3, amount field | `1,234` style values | Ask which decimal separator; set `decimal_separator` |
| Exit 3, `sheet` | Workbook has several sheets | Ask which sheet; set `sheet` |
| Exit 3, `fee_sign` | Positive fees, no net column to decide | Ask whether fees are deductions; set `fee_sign` |
| Exit 1, "not valid UTF-8" | Legacy encoding (e.g. Windows-1256) | Ask the user to re-export as CSV UTF-8 or XLSX |
| Exit 1, "Required columns not found" | Header not recognised | Map it under `[sources.<source>.columns]` |
| Exit 1, unknown key | Typo in config | Fix the key name (see `assets/settletrail.toml`) |
| Exit 2 | Invariant failed | Report INVALID; ask the user to open an issue with synthetic data reproducing it |
| Many `ambiguous_match` | No shared references, many equal amounts | Ask for exports with transaction/payout references |
| All bank lines unmatched | Payout reference absent from bank text | Use `bank_include_patterns` to scope lines; request remittance detail |
| Unexpectedly many excluded rows | See `data_quality.csv` | Report the codes and rows to the user before interpreting results |
