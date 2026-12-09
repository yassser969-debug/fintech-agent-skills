# Contributing

Thank you for considering a contribution. Financial correctness comes first: a smaller change with a
clear test is preferred to a large one.

## Ground rules
- **Synthetic data only.** Never attach real customer, card, bank or company records to an issue or
  pull request. Use `settletrail generate` or hand-written fictitious rows.
- No change may turn an ambiguous or unsupported case into a *confirmed* result without new evidence
  in the data.
- Keep the single source of financial logic in `src/settletrail/`. The skill only calls the CLI.

## Development setup
```bash
python -m venv .venv && source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest
```

## Proposing a financial rule
1. Open a "Financial edge case" issue: synthetic rows, the expected classification and evidence
   status, and why that status is justified.
2. Add a failing test (hand-computed expected values in comments).
3. Implement, then update `docs/matching-rules.md`, `docs/financial-methodology.md` and
   `RULESET_VERSION`.
4. Show that the adversarial profile still has zero false confirmations
   (`python -m pytest tests/test_synthetic.py`).

## Provider adapters
Use the "Provider adapter request" template. Include a link to the provider's public documentation
and a synthetic sample with the provider's column names.

## Pull requests
- One topic per pull request, with tests.
- Describe the financial effect of the change in plain language.
- CI must pass (tests on Python 3.11-3.13, skill validation, dependency audit).

## Questions worth discussing
See the end of `docs/roadmap.md`.

## AI assistance
This project was developed with AI assistance (Claude Code). Contributions made with AI tools are
welcome; the contributor is responsible for reviewing and testing them.
