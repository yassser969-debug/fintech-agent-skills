# Discoverability notes

Research on 2026-12-09. Nothing has been submitted anywhere; each listing needs the maintainer's
explicit decision. Requirements change; check each page before submitting.

| Channel | Type | Submission | Format expected | Notes |
|---|---|---|---|---|
| [skills.sh](https://skills.sh) (Vercel) | Leaderboard / directory | No form; skills installed with `npx skills add <owner/repo>` appear from CLI telemetry | Public GitHub repo with `SKILL.md` | Rankings come from anonymous install telemetry; Vercel reports attempts to inflate counts. Do not attempt to influence rankings |
| [block/agent-skills](https://github.com/block/agent-skills) | GitHub registry | Pull request adding a skill folder | `SKILL.md`, validated automatically on the PR | Goose ecosystem |
| [aSkills.dev](https://askills.dev/submit) | Directory | Web form with Git URL | Valid `SKILL.md`; eligibility checks for destructive commands | |
| [Awesome Skills](https://www.awesomeskills.dev/en/submit) | Directory | Paste GitHub URL | Auto-detected | States there is no moderation queue |
| [@skills](https://atskills.one/submit-skill) | Directory | Public GitHub directory with `SKILL.md` | | |
| [agentskills.io](https://agentskills.io) | Specification | n/a | | Reference for compatibility claims |

## Installation conventions to document
- Claude Code: copy the skill folder to `~/.claude/skills/` (personal) or `.claude/skills/` (project).
- OpenAI Codex: `.agents/skills/` in the repository (scanned up to the repo root) or `~/.agents/skills/`.
- Both require the engine: `pip install` from the Git tag, or a repository checkout.

## Audiences
Payment operations and finance operations teams, financial controllers, accountants who reconcile
PSP payouts, FinTech engineers building finance agents, and the Agent Skills community. Arabic
documentation (`README.ar.md`) targets finance teams in Saudi Arabia and the Gulf.

## Repository metadata
- Description: "Explainable, local-first payment settlement reconciliation (sales -> PSP -> bank) as a CLI and Agent Skill."
- Topics supported by the implementation: `fintech`, `agent-skills`, `financial-reconciliation`,
  `payment-reconciliation`, `financial-operations`, `financial-data`, `data-quality`, `python`.
  `claude-code` and `codex` are omitted until compatibility is verified by a real run.

## Rules the project follows
No paid or artificial stars, no automated posting, no fake accounts or testimonials, no adoption
claims that cannot be shown.
