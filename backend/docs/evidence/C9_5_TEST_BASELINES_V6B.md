# C9.5 test baselines after the V6A and V6B merges (dated evidence)

Recorded **30 November 2026** (V6B). Dated evidence: this page is a record, not a promise; re-measure before relying on it.
The evergreen description of the feature is [`../C9_5_MANAGED_REPLY_CONTENT_APPROVAL.md`](../C9_5_MANAGED_REPLY_CONTENT_APPROVAL.md).

## What was measured, and where

| Suite | Target (V6B handoff) | **Sandbox measurement (V6B)** | Owner's machine |
|---|---|---|---|
| Mailer default | 1877 passed, 5 skipped (1806 + 71 new V6B tests) | **1877 passed, 5 skipped**, exit 0, 172.5 s | *to be filled from `v6_compare` after the gate* |
| Mailer PostgreSQL + IMAP (`-m 'postgres or imap_e2e'`) | 167 passed, 0 skipped | **167 passed, 0 skipped**, exit 0, 232.2 s | *to be filled* |
| LeadBoost CI-mode (CI's command, fresh SQLite) | 1506 passed, 35 skipped | **1506 passed, 35 skipped**, exit 0, 300.5 s | *to be filled* |
| LeadBoost all-services (real Mailer process + PostgreSQL + Dovecot) | 1541 passed, 0 skipped | **1541 passed, 0 skipped**, exit 0, 461.4 s | *to be filled* |
| Frontend (`vitest`) | 145 | **not re-run**: no frontend file changed in V6A or V6B | last measured by the owner before V6A: 145 |
| Docker build | not run | **not run**: no Dockerfile or `requirements.txt` change | — |

Reference point measured the same way on pristine Mailer `main` (`c388576b…`) before any V6B change: **1806 passed, 5 skipped**, 102.5 s.
The 5 skipped Mailer tests are the same in both runs (2 need the Dovecot binary and root for `test_m3_imap_e2e.py`; 3 are the architecture
tests that skip on the files designated as SMTP/IMAP/LLM owners). LeadBoost's 35 CI-mode skips are by design: 25 Alembic tests and 2 mailbox-sync tests that need a disposable PostgreSQL, and 8 cross-service E2E tests that need a Mailer checkout (`MAILER_REPO_PATH`); all of them ran in the all-services run (0 skipped).

## The sandbox is not the owner's machine

* One CPU (the owner's machine has four), Python 3.12.3, pytest 7.4.4, FastAPI 0.114.2, pydantic 2.14.4, SQLAlchemy 2.1.9 (resolved by `pip`
  from the repositories' version ranges at measurement time).
* **PostgreSQL 16.15 and Dovecot 2.3.21 came from the Ubuntu archive, not from Docker** (the sandbox has none). The suites that need them ran
  with the same environment variables as the owner's proven arrays.
* Run as root, which the Dovecot-based tests require.

These numbers show the suites pass on a second, independent environment with the expected counts; they do not replace the owner's gate run.

## New tests in V6B (all in the Mailer; no LeadBoost test was added)

| File | Tests | Purpose |
|---|---|---|
| `tests/test_c95_alert_check.py` | 55 | the alert checker, fed with the output of the real operator-metrics functions |
| `tests/test_optout_suppression_trace.py` | 16 | opt-out and suppression on every send path, including two **known gaps pinned as current behaviour** |

Mutation checks: 11 of 11 mutants of the checker and 6 of 6 valid mutants of the production opt-out code were caught by these tests (logs in the V6B package).
