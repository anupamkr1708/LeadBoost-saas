#!/usr/bin/env python3
"""Read-only local operational measurements for the LeadBoost SaaS database (V6C slice D).

Selects only job and outreach-action timestamps, state labels, counters and the fixed job_type label. No payload,
error text, lead, contact or message content is selected, so the report holds counts, ages and labels. It writes
nothing (see open_readonly_engine) and adds no instrumentation or schema. The Mailer has its own database and its
own runner (LeadBoost-mail-agent scripts/c95_ops_measure.py); the two are not joined here. Definitions and usage:
backend/docs/OPS_MEASUREMENTS.md.

    export OPS_DB_URL='postgresql://postgres:...@127.0.0.1:56432/leadboost_test'     # a local Docker PostgreSQL
    python backend/scripts/c95_ops_measure.py --window-hours 24 --out-dir "$HOME/ops-out-saas"
"""

import argparse
import json
import math
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import DateTime, Integer, String, and_, create_engine, func, select, table, text
from sqlalchemy import column as sa_column
from sqlalchemy.engine import Connection, Engine, make_url

DEFAULT_MIN_N = 20
DEFAULT_MAX_ROWS = 200_000
LOCAL_HOSTS = {None, "", "localhost", "127.0.0.1", "::1"}
REPORT_VERSION = "1"


# ------------------------------------------------------------------------------ time and statistics
def aware(dt: Optional[datetime]) -> Optional[datetime]:
    """Naive timestamps are treated as UTC (the services write UTC; some columns are timezone-naive)."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def parse_instant(text_value: str) -> datetime:
    dt = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
    return aware(dt)  # type: ignore[return-value]


def resolve_window(since: Optional[str], until: Optional[str], window_hours: float, now: Optional[str]
                   ) -> Tuple[datetime, datetime, datetime]:
    """Return (since, until, now). The window is [since, until): since inclusive, until exclusive."""
    now_dt = parse_instant(now) if now else datetime.now(timezone.utc)
    until_dt = parse_instant(until) if until else now_dt
    since_dt = parse_instant(since) if since else until_dt - timedelta(hours=window_hours)
    if since_dt >= until_dt:
        raise ValueError("--since must be earlier than --until")
    return since_dt, until_dt, now_dt


def percentile_nearest_rank(sorted_values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile (q in (0,1]); defined for any n >= 1 and never interpolates."""
    return sorted_values[max(1, math.ceil(q * len(sorted_values))) - 1]


def summarize_durations(values: Sequence[float], min_n: int, excluded: Optional[Dict[str, int]] = None) -> dict:
    """P50/P95 in seconds by nearest rank. Percentiles are withheld below min_n observations."""
    n = len(values)
    out: Dict[str, Any] = {"n": n, "unit": "seconds", "method": "nearest-rank", "excluded": excluded or {}}
    if n == 0:
        out.update(reported=False, reason="no observations")
    elif n < min_n:
        out.update(reported=False, reason=f"n={n} is below the minimum {min_n}; percentiles withheld")
    else:
        s = sorted(values)
        out.update(reported=True, p50=round(percentile_nearest_rank(s, 0.50), 3),
                   p95=round(percentile_nearest_rank(s, 0.95), 3), max=round(s[-1], 3))
    return out


def seconds_between(later: Optional[datetime], earlier: Optional[datetime], excluded: Dict[str, int]) -> Optional[float]:
    if later is None or earlier is None:
        excluded["missing_timestamp"] = excluded.get("missing_timestamp", 0) + 1
        return None
    d = (aware(later) - aware(earlier)).total_seconds()  # type: ignore[operator]
    if d < 0:
        excluded["negative_duration"] = excluded.get("negative_duration", 0) + 1
        return None
    return d


def share(numerator: int, denominator: int, what: str) -> dict:
    if denominator == 0:
        return {"value": None, "numerator": numerator, "denominator": 0, "reason": f"zero denominator: no {what}"}
    return {"value": round(numerator / denominator, 4), "numerator": numerator, "denominator": denominator}


def age_seconds(now: datetime, ts: Optional[datetime]) -> Optional[float]:
    return None if ts is None else round((now - aware(ts)).total_seconds(), 1)  # type: ignore[operator]


# ------------------------------------------------------------------------------- read-only connection
def open_readonly_engine(url: str, allow_remote: bool = False, statement_timeout_ms: int = 30_000) -> Tuple[Engine, dict]:
    """SQLite: file opened with mode=ro plus PRAGMA query_only. PostgreSQL: default_transaction_read_only=on,
    a statement timeout, and SET TRANSACTION READ ONLY on every connection. Non-loopback hosts are refused
    unless allow_remote is set (so a production URL in the environment cannot be hit by accident)."""
    u = make_url(url)
    backend = u.get_backend_name()
    if backend == "sqlite":
        path = u.database
        if not path or path == ":memory:":
            raise ValueError("SQLite needs a file path (a read-only open of :memory: is meaningless)")
        if not os.path.isfile(path):
            raise ValueError("SQLite file does not exist")
        eng = create_engine("sqlite://", creator=lambda: sqlite3.connect(f"file:{path}?mode=ro", uri=True))
        from sqlalchemy import event

        @event.listens_for(eng, "connect")
        def _ro(dbapi_conn, _):  # pragma: no cover - exercised through the tests
            dbapi_conn.execute("PRAGMA query_only=ON")

        return eng, {"dialect": "sqlite", "target": "local file", "read_only": "mode=ro + PRAGMA query_only"}
    if backend != "postgresql":
        raise ValueError(f"unsupported database backend {backend!r} (sqlite and postgresql only)")
    # libpq can route through a host address or a service file independently of the URL host.
    if {"hostaddr", "service", "dbname"} & u.query.keys() or os.getenv("PGHOSTADDR") or os.getenv("PGSERVICE"):
        raise ValueError("use a single PostgreSQL host; hostaddr, service and dbname overrides are unsupported")
    query_host = u.query.get("host")
    if query_host is not None and u.host:
        raise ValueError("specify the PostgreSQL host only once")
    host = u.host or query_host or os.getenv("PGHOST") or "127.0.0.1"
    if not isinstance(host, str) or "," in host:
        raise ValueError("specify a single PostgreSQL host")
    local = host in LOCAL_HOSTS or host.startswith("/")
    if not local and not allow_remote:
        raise ValueError("refusing a non-loopback PostgreSQL host without --allow-remote")
    u = u.difference_update_query(["host"]).set(drivername="postgresql+psycopg2")
    eng = create_engine(u, connect_args={"host": host, "options": f"-c default_transaction_read_only=on -c statement_timeout={statement_timeout_ms}"})
    return eng, {"dialect": "postgresql", "target": "local" if local else "REMOTE (--allow-remote)",
                 "read_only": "default_transaction_read_only=on + SET TRANSACTION READ ONLY + statement_timeout"}


def begin_readonly(engine: Engine) -> Connection:
    conn = engine.connect()
    if engine.dialect.name == "postgresql":
        conn.execute(text("SET TRANSACTION READ ONLY"))
    return conn


# --------------------------------------------------------------------------------------- reporting
def metric(mid: str, kind: str, definition: dict, **result: Any) -> dict:
    return {"id": mid, "kind": kind, "definition": definition, **result}


def unsupported(mid: str, why: str, would_need: str) -> dict:
    return {"id": mid, "kind": "unsupported", "reason": why, "would_need": would_need}


def _fmt(v: Any) -> str:
    return json.dumps(v, default=str, sort_keys=True)


def render_markdown(report: dict) -> str:
    L = [f"# Local operational measurements: {report['service']}", "",
         "Synthetic or local data only unless you pointed it at a database yourself. Gauges are 'as of now'; "
         "rates and latencies describe the creation-time cohort in the window. A latency or rate printed here is "
         "a measurement of THIS database over THIS window; it is not a service-level claim.", "",
         f"- Database: {report['database']['dialect']} ({report['database']['target']}); protection: "
         f"{report['database']['read_only']}",
         f"- Window: {report['window']['since']} to {report['window']['until']} (since inclusive, until exclusive); "
         f"now = {report['window']['now']}",
         f"- Minimum observations for P50/P95: {report['min_n']}; row cap per query: {report['max_rows']}",
         f"- Run status: {report['run_status']}", ""]
    for m in report["metrics"]:
        L.append(f"## {m['id']} ({m['kind']})")
        if m["kind"] == "unsupported":
            L += [f"Not measured: {m['reason']}", f"Would need: {m['would_need']}", ""]
            continue
        d = m["definition"]
        L.append("Definition: " + "; ".join(f"{k}: {v}" for k, v in d.items()))
        res = {k: v for k, v in m.items() if k not in ("id", "kind", "definition")}
        L += ["", "```json", json.dumps(res, indent=2, default=str, sort_keys=True), "```", ""]
    L += ["## Notes to fill in by hand", "", "- What was running during the window:", "- Anything unusual (deploys, restarts):",
          "- Decision or follow-up:", ""]
    return "\n".join(L) + "\n"


def run_cli(service: str, collect, argv: Optional[Sequence[str]]) -> int:
    p = argparse.ArgumentParser(description=f"Read-only local operational measurements for the {service} database.")
    p.add_argument("--db-url-env", default="OPS_DB_URL", help="environment variable holding the database URL "
                   "(never pass a URL on the command line: it would land in shell history)")
    p.add_argument("--since"); p.add_argument("--until")
    p.add_argument("--window-hours", type=float, default=24.0)
    p.add_argument("--now", help="ISO instant used as 'now' (default: the real clock); for reproducible runs")
    p.add_argument("--min-n", type=int, default=DEFAULT_MIN_N)
    p.add_argument("--max-rows", type=int, default=DEFAULT_MAX_ROWS)
    p.add_argument("--stuck-after-s", type=int, default=300)
    p.add_argument("--allow-remote", action="store_true")
    p.add_argument("--out-dir", required=True)
    a = p.parse_args(argv)
    url = os.environ.get(a.db_url_env)
    if not url:
        print(f"ERROR: set {a.db_url_env} to the database URL (read-only user recommended).", file=sys.stderr)
        return 2
    try:
        if a.max_rows < 1:
            raise ValueError("--max-rows must be positive")
        since, until, now = resolve_window(a.since, a.until, a.window_hours, a.now)
        engine, dbinfo = open_readonly_engine(url, allow_remote=a.allow_remote)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    report = {"report_version": REPORT_VERSION, "service": service, "database": dbinfo,
              "window": {"since": since.isoformat(), "until": until.isoformat(), "now": now.isoformat()},
              "min_n": a.min_n, "max_rows": a.max_rows, "stuck_after_s": a.stuck_after_s, "metrics": []}
    try:
        with begin_readonly(engine) as conn:
            report["metrics"] = collect(conn, now, since, until, a)
        report["run_status"] = "complete"
    except Exception as exc:  # report the class only: messages can carry connection details
        print(f"ERROR: measurement failed ({type(exc).__name__}); nothing was written to the database.", file=sys.stderr)
        return 1
    os.makedirs(a.out_dir, exist_ok=True)
    with open(os.path.join(a.out_dir, "ops_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, default=str, sort_keys=True)
        fh.write("\n")
    md = render_markdown(report)
    with open(os.path.join(a.out_dir, "ops_report.md"), "w", encoding="utf-8") as fh:
        fh.write(md)
    print(md)
    return 0


SERVICE = "saas"

jobs = table(
    "jobs", sa_column("job_type", String), sa_column("status", String), sa_column("attempt_count", Integer),
    sa_column("available_at", DateTime(timezone=True)), sa_column("claimed_at", DateTime(timezone=True)),
    sa_column("lease_expires_at", DateTime(timezone=True)), sa_column("started_at", DateTime(timezone=True)),
    sa_column("completed_at", DateTime(timezone=True)), sa_column("created_at", DateTime(timezone=True)))
actions = table(
    "outreach_actions", sa_column("state", String), sa_column("approved_at", DateTime(timezone=True)),
    sa_column("submitted_at", DateTime(timezone=True)), sa_column("dispatch_attempts", Integer),
    sa_column("created_at", DateTime(timezone=True)), sa_column("updated_at", DateTime(timezone=True)))

JOB_STATES = ("PENDING", "CLAIMED", "RUNNING", "SUCCEEDED", "RETRY_WAIT", "FAILED", "CANCELLED")
JOB_FINISHED = ("SUCCEEDED", "FAILED")
ACTION_STATES = ("pending_review", "approved", "dispatching", "submitted", "dispatch_failed", "cancelled")


def collect(conn: Connection, now: datetime, since: datetime, until: datetime, a: argparse.Namespace) -> List[dict]:
    out: List[dict] = []
    window = {"window": f"created_at in [{since.isoformat()}, {until.isoformat()})"}
    in_win_j = and_(jobs.c.created_at >= since, jobs.c.created_at < until)
    in_win_a = and_(actions.c.created_at >= since, actions.c.created_at < until)

    # ---- gauges (as of now)
    counts = dict(conn.execute(select(jobs.c.status, func.count()).group_by(jobs.c.status)).all())
    due = conn.execute(select(func.count(), func.min(jobs.c.available_at)).where(and_(
        jobs.c.status.in_(("PENDING", "RETRY_WAIT")), jobs.c.available_at <= now))).one()
    expired = conn.execute(select(func.count(), func.min(jobs.c.lease_expires_at)).where(and_(
        jobs.c.status.in_(("CLAIMED", "RUNNING")), jobs.c.lease_expires_at < now))).one()
    out.append(metric("job_queue_gauge", "gauge", {
        "population": "every jobs row, all time, by current status", "window": "none: as of now",
        "timestamp_origin": "available_at (due work) / lease_expires_at (stuck work)", "unit": "count; seconds",
        "note": "oldest due work = PENDING or RETRY_WAIT rows whose available_at has passed; 'expired leases' = "
                "CLAIMED/RUNNING rows past lease_expires_at (the in-process worker reclaims these; a non-zero value "
                "that stays non-zero means no worker is running)"},
        counts={s: counts.get(s, 0) for s in JOB_STATES}, unrecognised_statuses=sorted(set(counts) - set(JOB_STATES)),
        due_pending_n=due[0], oldest_due_age_s=age_seconds(now, due[1]),
        expired_lease_n=expired[0], oldest_expired_lease_age_s=age_seconds(now, expired[1])))

    ac = dict(conn.execute(select(actions.c.state, func.count()).group_by(actions.c.state)).all())
    stuck_cut = now - timedelta(seconds=a.stuck_after_s)
    stuck = conn.execute(select(func.count()).where(and_(actions.c.state == "dispatching",
                         func.coalesce(actions.c.updated_at, actions.c.created_at) < stuck_cut))).scalar_one()
    pend = conn.execute(select(func.min(actions.c.created_at)).where(actions.c.state == "pending_review")).scalar_one()
    out.append(metric("outreach_action_gauge", "gauge", {
        "population": "every outreach_actions row, all time, by current state", "window": "none: as of now",
        "timestamp_origin": "updated_at, falling back to created_at when never updated (dispatching); created_at "
                            "(pending_review)", "unit": "count; seconds",
        "note": f"'dispatching' is a short-lived machine claim; rows older than --stuck-after-s={a.stuck_after_s} are "
                "candidates for the stranded-claim follow-up; 'pending_review' is a human wait, not a backlog"},
        counts={s: ac.get(s, 0) for s in ACTION_STATES}, unrecognised_states=sorted(set(ac) - set(ACTION_STATES)),
        dispatching_older_than_threshold_n=stuck, oldest_pending_review_age_s=age_seconds(now, pend)))

    # ---- job cohort
    jc = dict(conn.execute(select(jobs.c.status, func.count()).where(in_win_j).group_by(jobs.c.status)).all())
    jcounts = {s: jc.get(s, 0) for s in JOB_STATES}
    finished = jcounts["SUCCEEDED"] + jcounts["FAILED"]
    retried = conn.execute(select(func.count()).where(and_(in_win_j, jobs.c.status.in_(JOB_FINISHED),
                           jobs.c.attempt_count > 1))).scalar_one()
    out.append(metric("job_cohort_outcomes", "rate", {
        "population": "jobs rows created in the window", **window, "timestamp_origin": "created_at",
        "terminal_state": "SUCCEEDED, FAILED (CANCELLED excluded from shares)",
        "denominator": "finished = SUCCEEDED + FAILED", "unit": "share (0-1) and counts",
        "note": "rows still PENDING/CLAIMED/RUNNING/RETRY_WAIT are excluded (right-censored). 'retried' = attempt_count > 1 "
                "on a finished job; attempt history is not stored, only the counter"},
        created_n=sum(jc.values()), counts=jcounts,
        failed_share_of_finished=share(jcounts["FAILED"], finished, "finished jobs"),
        retried_share_of_finished=share(retried, finished, "finished jobs")))

    cols = {"queue_wait_last_attempt": (jobs.c.claimed_at, jobs.c.available_at),
            "run_time_last_attempt": (jobs.c.completed_at, jobs.c.started_at),
            "end_to_end_created_to_completed": (jobs.c.completed_at, jobs.c.created_at)}
    sel = select(jobs.c.job_type, jobs.c.claimed_at, jobs.c.available_at, jobs.c.completed_at, jobs.c.started_at,
                 jobs.c.created_at).where(and_(in_win_j, jobs.c.status == "SUCCEEDED")).limit(a.max_rows)
    rows = conn.execute(sel).all()
    idx = {"claimed_at": 1, "available_at": 2, "completed_at": 3, "started_at": 4, "created_at": 5}
    for name, (later, earlier) in cols.items():
        per: Dict[str, List[float]] = {}
        ex_by: Dict[str, Dict[str, int]] = {}
        for r in rows:
            ex = ex_by.setdefault(r[0], {})
            d = seconds_between(r[idx[later.name]], r[idx[earlier.name]], ex)
            if d is not None:
                per.setdefault(r[0], []).append(d)
        out.append(metric(f"job_latency_{name}", "latency", {
            "population": "SUCCEEDED jobs created in the window, by job_type (a fixed label)", **window,
            "timestamp_origin": f"{earlier.name}", "terminal_state": f"SUCCEEDED; end = {later.name}", "unit": "seconds",
            "note": "started_at/claimed_at/available_at hold the LAST attempt only (a retry overwrites them), so "
                    "per-attempt time and total backoff are not recoverable; end-to-end includes retry waits"
                    if name != "end_to_end_created_to_completed" else "includes queue wait, retries and backoff"},
            by_job_type={t: summarize_durations(per.get(t, []), a.min_n, ex_by.get(t, {})) for t in sorted(ex_by)},
            truncated_at_max_rows=len(rows) >= a.max_rows))

    # ---- outreach action cohort
    oc = dict(conn.execute(select(actions.c.state, func.count()).where(in_win_a).group_by(actions.c.state)).all())
    ocounts = {s: oc.get(s, 0) for s in ACTION_STATES}
    resolved = ocounts["submitted"] + ocounts["dispatch_failed"]
    out.append(metric("outreach_action_cohort_outcomes", "rate", {
        "population": "outreach_actions rows created in the window (LeadBoost authorisations)", **window,
        "timestamp_origin": "created_at", "terminal_state": "submitted, dispatch_failed (cancelled excluded)",
        "denominator": "resolved = submitted + dispatch_failed", "unit": "share (0-1) and counts",
        "note": "'submitted' means the Mailer ACCEPTED the dispatch request. It is not 'sent': whether SMTP "
                "accepted the message is recorded only in the Mailer database. Rows still pending_review/approved/"
                "dispatching are excluded (right-censored)"},
        created_n=sum(oc.values()), counts=ocounts,
        dispatch_failed_share_of_resolved=share(ocounts["dispatch_failed"], resolved, "resolved actions")))
    arow = conn.execute(select(actions.c.submitted_at, actions.c.approved_at).where(and_(
        in_win_a, actions.c.state == "submitted")).limit(a.max_rows + 1)).all()
    truncated = len(arow) > a.max_rows
    if truncated:
        latency = {"reported": False, "reason": "submitted action cohort exceeds --max-rows; percentiles withheld"}
    else:
        ex2: Dict[str, int] = {}
        vals = [d for d in (seconds_between(r[0], r[1], ex2) for r in arow) if d is not None]
        latency = summarize_durations(vals, a.min_n, ex2)
    out.append(metric("action_latency_approved_to_submitted", "latency", {
        "population": "submitted actions created in the window", **window, "timestamp_origin": "approved_at",
        "terminal_state": "submitted; end = submitted_at (Mailer accepted)", "unit": "seconds",
        "note": "excludes the human wait before approval; submitted_at is the LAST successful hand-off"},
        truncated_at_max_rows=truncated, **latency))
    att = dict(conn.execute(select(actions.c.dispatch_attempts, func.count()).where(and_(
        in_win_a, actions.c.state.in_(("submitted", "dispatch_failed")))).group_by(actions.c.dispatch_attempts)).all())
    buckets = {"0": 0, "1": 0, "2": 0, "3_or_more": 0, "null": 0}
    for k, v in att.items():
        buckets["null" if k is None else "3_or_more" if k >= 3 else str(max(k, 0))] += v
    out.append(metric("action_dispatch_attempts_distribution", "rate", {
        "population": "resolved (submitted or dispatch_failed) actions created in the window", **window,
        "timestamp_origin": "created_at", "unit": "count by dispatch_attempts bucket",
        "note": "a counter on the row, not an attempt log; 0 on a resolved row would indicate a counter that was not incremented"},
        buckets=buckets, resolved_n=resolved))

    out += [
        unsupported("completed_sends", "SaaS stores that the Mailer accepted a request, never whether SMTP sent it; "
                    "that state lives only in the Mailer database", "the Mailer runner's counts, or a local join of "
                    "exported (mailing_agent_reference = Mailer public_reference) pairs, not built in V6C"),
        unsupported("cross_service_latency", "needs rows from both databases joined locally on the opaque reference",
                    "a reviewed row-level export step (it would move identifiers into a file)"),
        unsupported("worker_heartbeat_history", "the in-process job worker persists no heartbeat; only lease expiry is visible",
                    "a persisted heartbeat or an external probe of /health"),
        unsupported("per_attempt_job_latency", "attempt_count is a counter; started_at/claimed_at are overwritten on retry",
                    "an append-only job attempt log"),
        unsupported("quota_reservation_to_enqueue_gaps", "reservation, lead insert and enqueue are separate commits with no "
                    "linking timestamp", "a reviewed schema change (see the follow-up issue draft)"),
        unsupported("cost_per_completed_workflow", "no token, model, price or per-job attribution columns exist for LLM calls",
                    "persisted usage with model and a dated price table"),
    ]
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    return run_cli(SERVICE, collect, argv)


if __name__ == "__main__":
    raise SystemExit(main())
