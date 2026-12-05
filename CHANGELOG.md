# Changelog

Notable changes to LeadBoost SaaS, newest first. Dates are the merge dates on `main`. This repository has no
release tags yet; the exact commands for creating them later are in
[`backend/docs/RELEASE_HYGIENE.md`](backend/docs/RELEASE_HYGIENE.md#tags). The companion Mailer repository keeps its own
`CHANGELOG.md` once its V6C pull request is merged.

Several entries describe code or documents that were merged but have not been exercised against a hosted
deployment. Hosted acceptance is tracked separately in
[#20](https://github.com/anupamkr1708/LeadBoost-saas/issues/20); nothing below claims it.

## Unreleased (V6C, issue [#21](https://github.com/anupamkr1708/LeadBoost-saas/issues/21))

- Release hygiene: weekly grouped Dependabot configuration (pip, npm, Docker, GitHub Actions), this changelog and the
  tag procedure. No dependency version changed.
- Honest product claims: `backend/docs/KNOWN_LIMITATIONS.md`, README corrections and a few landing/billing strings
  that said "verified" or promised plan changes the code does not perform.
- Website identity benchmark tooling in `backend/discovery_eval/` (seeded stratified sample, blank labelling sheet,
  scoring command) and its documentation. No labels are included; a person has to label.
- Local, read-only operational measurement queries and a runner (`backend/scripts/c95_ops_measure.py`).
- Decision notes: evolving the conversation status vocabulary; recovering a stale or cancelled managed reply.

## 2026-12-03 — [#24](https://github.com/anupamkr1708/LeadBoost-saas/pull/24) C9.5 operability (V6B), documents only

Minimum alerts for both services, LeadBoost data-retention note, test baselines after the V6A/V6B merges, rollout
rehearsal results filled from recorded facts. Merge commit `ba437bd047d6521d32bb741a3057e4b3297f029d`.

## 2026-11-29 — [#23](https://github.com/anupamkr1708/LeadBoost-saas/pull/23) C9.5 rollout rehearsal (V6A)

Alembic adoption rehearsal harness for a restored dump copy, read-only hosted smoke verifier, rollout and rollback
runbook, smoke-test kit with a blank acceptance record, restore drill. Merge commit `f5fc2fa0687ae74414878e67f02f80039a3b8ca4`.
The restored dump was older than the baseline; adoption to a clean head was not demonstrated (decision D4 is open).

## 2026-11-23 — [#22](https://github.com/anupamkr1708/LeadBoost-saas/pull/22) C9.5 hardening

Read transaction ended before `get_reply_draft` calls the Mailer; Docker base image pinned by digest and Playwright
pinned by version; cross-service E2E pinned to the merged Mailer commit. Merge commit
`17b3c2bd56f242ae2ea005fc162cca857cb9eacd` — the **C9.5 feature/tag target** for this repository.

## 2026-11-20 — [#18](https://github.com/anupamkr1708/LeadBoost-saas/pull/18) Managed reply review UI

Exact-content reply approval orchestration, reply composer and review workflow, stale-approval state, vitest, and the
`libatomic1` Docker fix. Merge commit `a50731b`.

## 2026-10-30 — [#17](https://github.com/anupamkr1708/LeadBoost-saas/pull/17) Approved reply actions

Approved reply actions using opaque Mailer reply references, with the reply-reference migration. Merge commit `ba462ea`.
