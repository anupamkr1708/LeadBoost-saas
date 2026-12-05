# Local operational measurements (SaaS database)

`backend/scripts/c95_ops_measure.py` answers a few operating questions from the LeadBoost SaaS database without
changing it, adding instrumentation or adding schema. The Mailer has its own database and its own runner
(`scripts/c95_ops_measure.py` in LeadBoost-mail-agent, documented in its `docs/OPS_MEASUREMENTS.md`); the two are **not
joined**. It is a local, read-only tool, not monitoring, and a number it prints describes that database over that window.

## Run it (WSL, against the Docker PostgreSQL on your machine, never Supabase)

```bash
source /mnt/g/DEV/verification/c95-v3-baseline/env2.sh            # sets PG_PORT, PG_PW
export OPS_DB_URL="postgresql://postgres:${PG_PW}@127.0.0.1:${PG_PORT}/leadboost_local"   # your local database name
cd "$LB_V6C/backend" && "$LB_PY" scripts/c95_ops_measure.py --window-hours 24 --out-dir "$HOME/ops-out-saas"
unset OPS_DB_URL
```

Same options, protections and output rules as the Mailer runner: URL from the environment only; non-loopback PostgreSQL
refused without `--allow-remote`; `default_transaction_read_only=on`, `statement_timeout` and `SET TRANSACTION READ ONLY`
(SQLite: `mode=ro` + `PRAGMA query_only`); no free-text column is selected (tests check a canary); `--stuck-after-s`
(default 300) sets the `dispatching` threshold.

Submitted-action latency reads one extra row to detect an oversized cohort. When the cohort exceeds
`--max-rows`, the report sets `truncated_at_max_rows` and withholds P50/P95. Narrow the window or
increase the cap to measure the full cohort. A cohort exactly at the cap remains eligible.

PostgreSQL uses a single validated host from the URL or PGHOST, defaulting to 127.0.0.1.
Specify a Unix socket directory explicitly. Conflicting hosts, host lists, service and hostaddr
overrides are refused.

## Definitions

Gauges are as of `now`. Rates and latencies use the creation cohort (`created_at` in `[since, until)`); in-flight rows are
excluded from shares (right-censored); percentiles are nearest-rank and withheld below `--min-n`.

| Metric | Kind | Population | Origin → end | Denominator | Unit |
|---|---|---|---|---|---|
| `job_queue_gauge` | gauge | every `jobs` row by status | oldest `available_at` of due PENDING/RETRY_WAIT → now; `lease_expires_at` of CLAIMED/RUNNING past lease → now | none | count, seconds |
| `outreach_action_gauge` | gauge | every `outreach_actions` row by state | `dispatching`: `updated_at` (else `created_at`) older than `--stuck-after-s`; `pending_review`: `created_at` → now | none | count, seconds |
| `job_cohort_outcomes` | rate | jobs created in the window | status now | finished = SUCCEEDED + FAILED | share, counts |
| `job_latency_queue_wait_last_attempt` | latency | SUCCEEDED jobs in the cohort, per `job_type` | `available_at` → `claimed_at` | n per type | seconds |
| `job_latency_run_time_last_attempt` | latency | same | `started_at` → `completed_at` | n per type | seconds |
| `job_latency_end_to_end_created_to_completed` | latency | same | `created_at` → `completed_at` (includes retries and backoff) | n per type | seconds |
| `outreach_action_cohort_outcomes` | rate | actions created in the window | state now | resolved = submitted + dispatch_failed | share, counts |
| `action_latency_approved_to_submitted` | latency | `submitted` actions in the cohort | `approved_at` → `submitted_at` | n | seconds |
| `action_dispatch_attempts_distribution` | rate | resolved actions in the cohort | `dispatch_attempts` bucket | resolved actions | count |

`submitted` means the **Mailer accepted a dispatch request**. It is not `sent`: whether SMTP accepted the message is
recorded only in the Mailer database. `retried` means `attempt_count > 1` on a finished job (a counter, not a log).
`started_at`, `claimed_at` and `available_at` hold the **last attempt** only, so per-attempt times and total backoff are not
recoverable. Gauges are not event rates: a non-zero `expired_lease_n` that stays non-zero means no worker is running.

## Reported as unsupported

| Measurement | Why not | Would need |
|---|---|---|
| Completed sends, delivery | SaaS stores only that the Mailer accepted a request | the Mailer runner's counts |
| Cross-service latency | needs both databases joined on `mailing_agent_reference` = Mailer `public_reference` (the identity the code hands back) | a reviewed row-level export; it would put identifiers in a file |
| Worker heartbeat history | the in-process job worker persists no heartbeat | a persisted heartbeat or an external probe |
| Per-attempt job latency | `attempt_count` is a counter; timestamps overwritten on retry | an append-only attempt log |
| Quota reservation → enqueue gaps | reservation, lead insert and enqueue are separate commits with no linking timestamp | a reviewed schema change |
| Cost per completed workflow | no token, model, price or per-job attribution columns | persisted usage plus a dated price table |

None of these is added here; each would be a separately reviewed change with backfill, compatibility, rollback and
PostgreSQL tests.

## Tests and what they show

`backend/tests/infrastructure/test_c95_ops_measure.py` creates the **real schema** from the application models (in a
subprocess), loads a synthetic fixture with known answers (retried and failed jobs, NULL and negative timestamps, rows
at the window edges, an expired lease, stuck `dispatching` rows, empty database and window, below-minimum samples) and
checks both that the script's columns exist in the models and the answers on SQLite; the same assertions run on
PostgreSQL when `OPS_MEASURE_PG_ADMIN_URL` is set (otherwise one visible skip). Timings in those tests and in the sample
report are **fixture demonstrations** of the arithmetic, not performance results.
