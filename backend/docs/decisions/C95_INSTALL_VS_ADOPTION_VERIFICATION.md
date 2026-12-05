# Fresh install and legacy adoption are different verifications

Status: documentation only; **no migration, restamp, DDL or change to the legacy gate is made by V6C**. Decision **D4 stays
open** (does the next installation have to retain existing data?). Sources: `backend/docs/C9_5_ROLLOUT_RUNBOOK.md` and
`backend/docs/evidence/ROLLOUT_REHEARSAL_RESULTS.md`.

## Facts on record

- Mailer numbered migrations run through `013_external_dispatch_content_approval.py` and the release wrapper
  (`scripts/migrate_release.sh`) lists it. SaaS Alembic has one head, `e5c9a3b7d214`.
- The Mailer synthetic rehearsal recorded 63/63 on the run that was recorded; later harness revisions have their own
  results and are not the same evidence.
- The restored SaaS dump was **older than the baseline**: the documented verification exited **1 with 19 problems** and the
  procedure stopped and changed nothing. Adoption to a clean head was **not demonstrated**.
- A wrong-order startup (`create_all` before Alembic) created three tables and left the schema `mixed`; `alembic upgrade
  head` then failed, yet `/live` and `/ready` both answered 200 (`/ready` is `SELECT 1`).

## Two separate paths

| | Fresh install | Legacy adoption (existing data kept) |
|---|---|---|
| Starting point | empty database | restored copy of a real database, any age |
| What passing proves | the migration chain builds the schema from nothing on PostgreSQL | that **this** copy reaches the head with its rows intact |
| Required checks | `alembic upgrade head` on an empty PostgreSQL; schema compared with the models; app starts; smoke read-only verifier | read-only probe of the copy (verdict), backup that restores with equal row counts, the documented adopt sequence on the copy, row counts before and after, then the same smoke verifier |
| Stop conditions | any migration error | probe verdict other than `clean-at-revision <baseline>`; verify exit 1; counts differ |
| What it must **never** be used for | claiming adoption works | claiming a fresh install works |

A migration that passes on an empty database is **not** evidence that a legacy database can be adopted, and the reverse.
Do not run `alembic stamp` on anything but a rehearsal copy. If D4 is "no data to keep", only the left column applies. If it
is "keep data", the right column must pass on a fresh dump first, and the older-than-baseline case needs its own decision.
