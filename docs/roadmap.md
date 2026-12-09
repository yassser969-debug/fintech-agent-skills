# Roadmap

Planned, not implemented. Order reflects expected value; nothing here is promised.

## Next (0.2)
- Provider adapters for documented exports (Stripe itemised payout reconciliation, Adyen settlement
  details), tested against published column definitions and synthetic files.
- Currency conversion with an explicit rate table (rate, source, date) and a separate FX line.
- Streaming Excel writer to cut memory use on large runs.
- Verified installation runs in Claude Code and OpenAI Codex, recorded in CI where possible.

## Later
- Exception resolution log (reviewer, decision, evidence) carried between runs.
- Period-to-period comparison and recurring-exception analysis.
- Provider settlement calendars instead of single lag values.
- Multi-merchant partitioning.
- Saudi and European provider export mappings once public specifications or synthetic samples are
  available.

## Not planned
Payments, transfers, refunds, journal postings, cloud hosting, telemetry, machine-learning matching.

## Open questions for practitioners
- How should a reconciliation engine distinguish timing differences from missing financial events?
- What constitutes sufficient evidence to confirm a partial payout?
- When should amount-based matching remain unresolved?
- How should reserve movements be represented in financial workpapers?
- Which evidence should be required before classifying an exception as resolved?

Answers are welcome as GitHub issues, ideally with a synthetic example.
