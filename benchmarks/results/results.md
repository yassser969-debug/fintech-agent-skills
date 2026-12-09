# Benchmark results (2026-12-09)

Measured by `benchmarks/run_benchmarks.py` on synthetic data (seed 2026). These are not real-world results.

## Environment

- python: 3.13.9
- os: Darwin 25.6.0
- machine: arm64
- cpu_count: 8
- cpu: Apple M3
- memory_gb: 8.0
- settletrail: 0.1.0
- openpyxl: 3.1.5

## Accuracy against synthetic ground truth

| Profile | Valid | Confirmed pairs | False confirmations | Confirmed precision | Recall (confirmed or supported) | Payout false confirmations | Injected scenarios detected | Status correct |
|---|---|---|---|---|---|---|---|---|
| basic | True | 62 | 0 | 1.0 | 1.0 | 0 | 14/14 | 14/14 |
| advanced | True | 82 | 0 | 1.0 | 1.0 | 0 | 8/8 | 8/8 |
| precision | True | 40 | 0 | 1.0 | 1.0 | 0 | 2/2 | 2/2 |
| arabic | True | 41 | 0 | 1.0 | 1.0 | 0 | 2/2 | 2/2 |
| adversarial | True | 40 | 0 | 1.0 | 1.0 | 0 | 12/12 | 12/12 |

## Performance (clean high-volume SAR data)

| Orders | Internal rows | Provider rows | Bank rows | Reconcile (s) | Reports incl. XLSX/HTML (s) | Peak RSS (MB) | Valid |
|---|---|---|---|---|---|---|---|
| 1,000 | 1,000 | 1,024 | 24 | 0.176 | 0.497 | 57.3 | True |
| 10,000 | 10,000 | 10,024 | 24 | 1.745 | 4.751 | 253.9 | True |
| 50,000 | 50,000 | 50,024 | 24 | 10.035 | 24.163 | 908.2 | True |

Reproduce with `python benchmarks/run_benchmarks.py`. Timings vary between machines and runs.
