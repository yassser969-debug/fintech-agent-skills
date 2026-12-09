<p align="center"><img src="docs/assets/logo.svg" alt="SettleTrail" width="360"></p>

**Explainable, privacy-first payment settlement reconciliation for financial professionals and AI agents.**

SettleTrail reconciles three records of the same money - your **sales records**, your **payment
provider's settlement report** and your **bank statement** - and explains every difference with the
source rows behind it. It runs locally, never guesses ambiguous data, and never initiates payments
or postings.

It ships as a command-line tool and as an [Agent Skill](skills/payment-settlement-reconciliation/SKILL.md)
(`payment-settlement-reconciliation`) that lets an AI agent run the deterministic engine instead of
doing arithmetic itself.

> Status: **v0.1.0, early release.** Tested on synthetic data only. See [limitations](docs/limitations.md).

## The problem

The bank deposit almost never equals the sales total. Fees are deducted, refunds and chargebacks are
netted, reserves hold funds back, payouts batch several days, some fail and are retried, some sales
settle after month-end. Matching tools tell you which records match. The question a finance team
actually has to answer is different: **what happened to the difference, and how sure are we?**

## What SettleTrail does

- **Three-layer matching**: internal records -> provider events -> settlement batches and payouts ->
  bank lines. Identifiers first; amount-only matches are never "confirmed".
- **A reconciliation bridge per currency** from the internal total to the bank total. Every line is an
  evidenced explanation with one of five statuses: *confirmed*, *supported but unconfirmed*,
  *ambiguous*, *insufficient evidence*, *unexplained*. The bridge must balance against independently
  summed totals or the run is marked INVALID.
- **Exception investigation**: each item has an amount, the rule applied, a plain explanation, the
  calculation, the source file and row, alternatives, and the evidence that would resolve it.
- **Stops and asks** when a date order (`01/03/2026`), a decimal separator (`1,234`), a sign or fee
  convention, or a worksheet is ambiguous.
- **Review queue** with a documented, configurable priority score and a reason for each rank.
- **Hypothetical scenarios** ("what if this line is a duplicate?") compared with the baseline and
  never mixed into confirmed figures.
- **Reproducible**: input hashes, configuration fingerprint, content fingerprint, rule and methodology
  versions in a run manifest.
- Arabic and English headers, Arabic-Indic digits, ISO 4217 precision (SAR, EUR, USD, KWD, JPY, ...).

<p align="center"><img src="docs/assets/architecture.svg" alt="Reconciliation layers and bridge" width="760"></p>

## Who it is for

Financial analysts, accountants, controllers, payment operations and internal audit teams who
reconcile PSP payouts, and developers building finance agents who need numbers they can trust.

## Install

Requires Python 3.11 or newer.

```bash
python -m pip install "git+https://github.com/yassser969-debug/fintech-agent-skills@v0.1.0"
```

Or from a clone:

```bash
git clone https://github.com/yassser969-debug/fintech-agent-skills.git
cd fintech-agent-skills
python -m pip install .
```

## Try it in two minutes

```bash
settletrail demo --out settletrail-demo
```

This generates fictitious SAR data and reconciles it. Open
`settletrail-demo/output/report.html` in a browser and `settletrail-demo/output/workpaper.xlsx` in
Excel. Expected summary:

```
SAR: internal 69,232.43 SAR -> bank 60,461.89 SAR; net difference -8,770.54 SAR;
     confirmed -4,062.41 SAR; not confirmed -4,708.13 SAR; unresolved exposure 5,767.71 SAR
```

![HTML report generated from the demo data](docs/assets/report-screenshot.jpg)

## Reconcile your own files

```bash
settletrail validate --internal sales.csv --provider settlement.xlsx --bank bank.csv
settletrail reconcile --internal sales.csv --provider settlement.xlsx --bank bank.csv \
  --config settletrail.toml --out reconciliation/
```

Column templates and a commented configuration file are in
[`skills/payment-settlement-reconciliation/assets/`](skills/payment-settlement-reconciliation/assets).
Headers such as `order id`, `transaction id`, `type`, `amount`, `fee`, `net`, `currency`, `date`,
`batch`, `payout id`, `description` (or their Arabic equivalents) are recognised automatically.

| Exit code | Meaning |
|---|---|
| 0 | Completed; all invariants passed |
| 1 | File, usage or configuration error |
| 2 | An invariant failed; outputs are marked INVALID |
| 3 | Stopped for a clarification; see `clarification.json` and set the answer in the config |

Hypothetical scenario:

```bash
settletrail scenario --internal sales.csv --provider settlement.xlsx --bank bank.csv \
  --scenario scenario.toml --out what-if/
```

## Outputs

| File | Purpose |
|---|---|
| `workpaper.xlsx` | Executive Summary, Reconciliation Bridge, Matched Records, Unmatched Records, Exceptions, Evidence Ledger, Review Queue, Data Quality, Investigation Scenarios, Run Information |
| `report.html` | Self-contained report for a browser (no external resources) |
| `summary.json`, `bridge.csv` | Totals, metrics, bridge lines |
| `exceptions.json` / `.csv`, `review_queue.csv`, `evidence_gaps.json` | Findings and next steps |
| `matches.csv`, `events.csv`, `unmatched_records.csv` | Record-level detail with file and row |
| `evidence_graph.json` | Links from source rows to matches, exceptions and bridge lines |
| `data_quality.json` / `.csv` | Excluded rows and warnings, produced before reconciliation |
| `manifest.json` | Versions, input hashes, fingerprints, invariant results |

## How to verify the results

- Add the bridge lines to the internal total; the result is the bank total in your bank file.
- Every exception lists `file:row` for each record it rests on.
- `manifest.json` records the SHA-256 of each input; rerun and compare `content_fingerprint`.
- The methodology and every formula are in [docs/financial-methodology.md](docs/financial-methodology.md);
  the rules in [docs/matching-rules.md](docs/matching-rules.md).

## Use with an AI agent

The skill lives in [`skills/payment-settlement-reconciliation`](skills/payment-settlement-reconciliation).
Install the engine (above), then copy the skill folder to where your agent loads skills:

- Claude Code: `~/.claude/skills/` or `<project>/.claude/skills/`
- OpenAI Codex: `~/.agents/skills/` or `<repo>/.agents/skills/`

The skill passes the agentskills.io reference validator. Running it inside Claude Code and Codex has
not yet been verified for this release.

Host agents process conversation content under their own settings and privacy policies. The engine
itself makes no network calls.

## Evaluation

On synthetic datasets with independently recorded ground truth (`benchmarks/run_benchmarks.py`, Apple
M3, 8 GB): zero false confirmed matches in every profile, all injected scenarios detected with the
expected evidence status; 50,000 orders reconciled in about 10 seconds. Full results:
[benchmarks/results/results.md](benchmarks/results/results.md). Synthetic results are not evidence of
accuracy on real data.

## Limitations

No currency conversion, no provider-specific adapters yet, one provider per run, synthetic testing
only, no audit opinion. Full list: [docs/limitations.md](docs/limitations.md).

## Documentation

[Methodology](docs/financial-methodology.md) · [Matching rules](docs/matching-rules.md) ·
[Evidence model](docs/evidence-model.md) · [Architecture](docs/architecture.md) ·
[Limitations](docs/limitations.md) · [Competitive research](docs/competitive-research.md) ·
[References](docs/references.md) · [Roadmap](docs/roadmap.md) ·
[Maintainer guide](docs/maintainer-guide.md) · [Security review](docs/security-review.md) ·
[العربية](README.ar.md)

## Contributing

Contributions with synthetic examples are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Report
security issues privately ([SECURITY.md](SECURITY.md)).

## Authorship and AI assistance

Maintained by Yasir Alotaibi. The code and documentation were developed with AI assistance (Claude
Code) under the maintainer's direction and review.

## Licence

MIT. Not financial, accounting or legal advice.
