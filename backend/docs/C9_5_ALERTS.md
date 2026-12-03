# C9.5 minimum alerts — one table for both services (issue #20, V6B)

The issue says "Minimum alerts (there are none today): held draft older than N hours, unknown > 0, dispatch_failed rate,
worker heartbeat missing, DB pool saturation. Decide who gets notified." This page is the answer, with an honest account of
what can and cannot be observed. The checker and its manual are in the Mailer repository:
[`docs/OPERATOR_ALERTS.md`](https://github.com/anupamkr1708/LeadBoost-mail-agent/blob/main/docs/OPERATOR_ALERTS.md)
and `scripts/c95_alert_check.py`.

**Status.** The checker has been tested only on fixtures built from the real endpoint code. **Nothing here has run against a
hosted service**, and the Mailer endpoints it reads are documented as not yet deployed (the worker one also needs migration
010). Rollout step "validate the alerts" is at the end of this page. No alert is routed anywhere yet: that is decision D-A below.

## 1. The five alerts, and what can actually see them

| # | Alert | Observable today? | Source | Threshold (starting point) | Owner |
|---|---|---|---|---|---|
| 1 | **Held draft older than N hours** | **Yes, by SQL only.** The Mailer's dispatch endpoint cannot see held drafts (they fall into `unrecognized_state_rows` together with cancelled ones). Two read-only queries, one per database, §3 | Mailer DB: `awaiting_approval`, age from `updated_at`; LeadBoost DB: `pending_review` with a draft requested, age from `reply_draft_requested_at` | **N = 24 h** (an unreviewed draft after a working day means nobody is looking; not measured) | owner |
| 2 | **`unknown` > 0** | Yes, via the checker (needs the PR-4 code deployed) | Mailer `GET /system/metrics/dispatch` → `states.unknown` | page at ≥ 1 | owner |
| 3 | **`dispatch_failed` rate** | **Partly.** The endpoint gives a cumulative failed count only; a rate needs two samples (checker `--state-file`) or SQL. LeadBoost shows `dispatch_failed` actions by SQL | Mailer `outcomes.failed_not_sent`; LeadBoost `outreach_actions.state='dispatch_failed'` | warn at ≥ 5 new failures between two checks | owner |
| 4 | **Worker heartbeat missing** | Yes, via the checker **after** PR-4 code **and migration 010** are live | Mailer `GET /system/metrics/worker` → `summary.fresh` | page when no fresh heartbeat (stale after 120 s); warn when more than one | owner |
| 5 | **DB pool saturation** | **No, not through the application, in either service.** Neither exports a pool metric (§2) | closest proxy: PostgreSQL's own connection count (§3) | none can be justified without a measurement | owner |

Failed dispatches include recipients on the suppression list and `live_sending_disabled`, so some failures are expected. For
`unknown`, resolution is by hand (find the message by its Message-ID in the Sent folder; never resend blindly).

## 2. What LeadBoost exports today (read from `core/observability/prometheus_metrics.py` and the registry)

`GET /metrics` exists, requires `METRICS_BEARER_TOKEN` (403 if it is unset or weak), and uses a **private** registry. The series
it can export are exactly these:

| Series | Kind | Meaning |
|---|---|---|
| `http_requests_total{method,path,status_code}` | counter | requests by route template and status |
| `http_request_duration_seconds{method,path}` | histogram | latency |
| `auth_attempts_total{result}` | counter | login attempts, `success`/`failure` |
| `discovery_runs_total`, `discovery_success_rate_pct`, `discovery_duration_seconds_avg`, `website_resolution_rate_pct` | gauges | lookback-window discovery numbers |
| `pipeline_runs_total`, `pipeline_success_rate_pct`, `pipeline_duration_seconds_avg` | gauges | lookback-window lead-pipeline numbers |
| `organizations_total`, `leads_total` | gauges | totals |

**Nothing about outreach actions, reply drafts, dispatch failures, job-queue depth, the Mailer integration, or the database pool
is exported.** `backend/monitoring/prometheus.yml` scrapes the backend and Prometheus itself and **defines no alert rules**.
The Grafana dashboard (`leadboost-overview.json`) shows request rate, error rate, p95 latency, auth attempts, the discovery and
pipeline gauges, totals, and two panels (`process_resident_memory_bytes`, `process_cpu_seconds_total`). **The registry has no
process collector (checked: no `process_*` series is produced), and those two queries carry no job filter, so those panels can
only ever show Prometheus's own process, not LeadBoost's.** A `5xx` rate alert is possible with what exists today
(`http_requests_total{status_code=~"5.."}`), but it is not one of the five requested and no rule file is added here.

Pool configuration (not usage): LeadBoost's engine uses `pool_size` 20, `max_overflow` 40, `pool_timeout` 30 s, overridable by
environment (`core/infrastructure/database/__init__.py`), **per process**; how many processes Railway runs is unknown. The
Mailer's engine (`mailer_agent/db.py`) passes no pool arguments, so it uses SQLAlchemy's defaults (5 + 10 overflow, 30 s timeout
for PostgreSQL), also per process (`Procfile`: two gunicorn workers for the API, plus the worker process). The limit that actually bites is the
database's connection cap (and the session pooler's, `FACTS: SUPABASE` not supplied → **unknown**).

## 3. Read-only SQL (counts, ages and states only; no addresses or content)

LeadBoost database — replies waiting for a human (includes drafts still being generated, so a recently requested one is normal):

```sql
BEGIN READ ONLY;
SELECT count(*) AS awaiting_review,
       min(reply_draft_requested_at) AS oldest_requested,
       round(extract(epoch FROM (now() - min(reply_draft_requested_at))) / 3600.0, 1) AS oldest_hours
FROM outreach_actions
WHERE state = 'pending_review' AND reply_draft_requested_at IS NOT NULL;
COMMIT;
```

```sql
BEGIN READ ONLY;
SELECT count(*) AS failed_last_24h
FROM outreach_actions
WHERE state = 'dispatch_failed' AND updated_at > now() - interval '24 hours';
COMMIT;
```

Either database — connection usage, the only pool-saturation proxy (compare with the cap; the session pooler may report differently):

```sql
BEGIN READ ONLY;
SELECT state, count(*) FROM pg_stat_activity WHERE datname = current_database() GROUP BY state ORDER BY 2 DESC;
SELECT current_setting('max_connections') AS max_connections;
COMMIT;
```

The Mailer's held-draft and failure-reason queries are in the Mailer's `docs/OPERATOR_ALERTS.md` §3. All of the above were
**executed on PostgreSQL 16 against the real schemas** in the V6B sandbox; the LeadBoost ones on empty tables (syntax and
columns validated, no populated result).

## 4. Who gets notified — decisions for the owner (not decided)

| | Decision | Options | Cheapest viable |
|---|---|---|---|
| D-A | Where alerts go | scheduled GitHub Actions run of the checker (failure e-mail) · `cron` plus a chat webhook · a hosted monitor | the scheduled Actions run, every 15 minutes; the example is `docs/examples/c95-alert-check.workflow.example` in the Mailer repo and is **not** installed |
| D-B | Who is paged | the owner only (there is no rota) | the owner |
| D-C | Held-draft age | N = 24 h is a guess | keep 24 h for the first weeks, then set it from real approval times |
| D-D | Pool saturation | measure first: sample the §3 connection query a few times during real use | no alert until a number exists |

## 5. Validate after the rollout (not yet done)

1. Mailer rolled out with PR-4 code and migration 010 (the runbook's guarded `--status` shows it). Until then the checker answers
   exit 3 (`404` = endpoint not deployed, `503` = operator key not configured) — that is expected and not a failure.
2. Run the checker once by hand: expect exit 0 with a fresh worker and an empty queue.
3. Stop the worker for about three minutes and run again: expect **PAGE**; start it and confirm OK. Paste both outputs into the
   hosted acceptance record. Until this is done the heartbeat alert is unproven.
4. Run the three SQL blocks above once and note the numbers as the baseline.

## 6. What this does not cover

LeadBoost's own availability (`GET /health` and `/ready`; `/ready` is `SELECT 1` and is not a schema check), the frontend, the
Vercel deployment, the Mailer API's `GET /health`, and queue age of LeadBoost's in-process job loop. No instrumentation was added.
