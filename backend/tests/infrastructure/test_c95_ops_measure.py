"""scripts/c95_ops_measure.py (SaaS) on a synthetic SQLite database with hand-computed answers.

Fixture results demonstrating the arithmetic and edge cases; not performance measurements of any service. An opt-in
PostgreSQL run (OPS_MEASURE_PG_ADMIN_URL) repeats the same assertions; without it that test is a visible skip.
"""

import hashlib
import importlib.util
import json
import os
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tests.infrastructure import c95_ops_fixture as fx

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "c95_ops_measure.py"
spec = importlib.util.spec_from_file_location("c95_ops_measure_saas", SCRIPT)
ops = importlib.util.module_from_spec(spec)
sys.modules["c95_ops_measure_saas"] = ops
spec.loader.exec_module(ops)
ADMIN = os.environ.get("OPS_MEASURE_PG_ADMIN_URL")


def _db(tmp_path, populate=True, name="ops.db"):
    path = tmp_path / name
    url = f"sqlite:///{path}"
    fx.make_schema(url)
    if populate:
        fx.load_known(url)
    return path


def _collect(url, min_n=20, hours=24.0, stuck=300, max_rows=200000):
    eng, _ = ops.open_readonly_engine(url)
    args = type("A", (), {"min_n": min_n, "max_rows": max_rows, "stuck_after_s": stuck})()
    with ops.begin_readonly(eng) as conn:
        res = ops.collect(conn, fx.FIXED_NOW, fx.FIXED_NOW - ops.timedelta(hours=hours), fx.FIXED_NOW, args)
    return {m["id"]: m for m in res}


def assert_known_answers(m):
    q = m["job_queue_gauge"]
    assert q["counts"]["PENDING"] == 2 and q["counts"]["RETRY_WAIT"] == 2 and q["counts"]["SUCCEEDED"] == 32
    assert q["due_pending_n"] == 3 and q["oldest_due_age_s"] == 500       # not-yet-due RETRY_WAIT is excluded
    assert q["expired_lease_n"] == 1 and q["oldest_expired_lease_age_s"] == 90   # future lease is not expired
    g = m["outreach_action_gauge"]
    assert g["counts"]["dispatching"] == 3 and g["dispatching_older_than_threshold_n"] == 2
    assert g["oldest_pending_review_age_s"] == 7200
    jc = m["job_cohort_outcomes"]
    assert jc["created_n"] == 39 and jc["counts"]["SUCCEEDED"] == 30 and jc["counts"]["FAILED"] == 2
    assert jc["failed_share_of_finished"] == {"value": round(2 / 32, 4), "numerator": 2, "denominator": 32}
    assert jc["retried_share_of_finished"] == {"value": round(6 / 32, 4), "numerator": 6, "denominator": 32}
    qw = m["job_latency_queue_wait_last_attempt"]["by_job_type"]
    assert (qw["discovery"]["n"], qw["discovery"]["p50"], qw["discovery"]["p95"]) == (25, 13, 24)
    assert qw["enrich"]["reported"] is False and qw["enrich"]["n"] == 3
    assert qw["export"]["n"] == 1 and qw["export"]["excluded"] == {"missing_timestamp": 1}
    rt = m["job_latency_run_time_last_attempt"]["by_job_type"]
    assert (rt["discovery"]["p50"], rt["discovery"]["p95"], rt["discovery"]["max"]) == (26, 48, 50)
    assert rt["export"]["excluded"] == {"negative_duration": 1}
    e2e = m["job_latency_end_to_end_created_to_completed"]["by_job_type"]
    assert (e2e["discovery"]["p50"], e2e["discovery"]["p95"]) == (40, 73)
    oc = m["outreach_action_cohort_outcomes"]
    assert oc["counts"]["submitted"] == 23 and oc["counts"]["dispatch_failed"] == 3 and oc["created_n"] == 33
    assert oc["dispatch_failed_share_of_resolved"] == {"value": round(3 / 26, 4), "numerator": 3, "denominator": 26}
    lat = m["action_latency_approved_to_submitted"]
    assert (lat["n"], lat["p50"], lat["p95"], lat["max"]) == (22, 11, 21, 22)
    assert lat["excluded"] == {"missing_timestamp": 1}
    d = m["action_dispatch_attempts_distribution"]["buckets"]
    assert d == {"0": 0, "1": 21, "2": 2, "3_or_more": 3, "null": 0}


def test_model_columns_cover_what_the_script_reads():
    cols = fx.real_columns()
    for tb in (ops.jobs, ops.actions):
        missing = {c.name for c in tb.c} - cols[tb.name]
        assert not missing, f"{tb.name}: script reads columns the real model lacks: {missing}"


def test_known_fixture_answers(tmp_path):
    assert_known_answers(_collect(f"sqlite:///{_db(tmp_path)}"))
    m = _collect(f"sqlite:///{_db(tmp_path, name='ops2.db')}", min_n=3)
    assert m["job_latency_queue_wait_last_attempt"]["by_job_type"]["enrich"]["p50"] == 10


def test_unsupported_measurements_are_reported_not_invented(tmp_path):
    m = _collect(f"sqlite:///{_db(tmp_path)}")
    for key in ("completed_sends", "cross_service_latency", "worker_heartbeat_history", "per_attempt_job_latency",
                "quota_reservation_to_enqueue_gaps", "cost_per_completed_workflow"):
        assert m[key]["kind"] == "unsupported" and m[key]["reason"] and m[key]["would_need"]


def test_empty_database_and_empty_window(tmp_path):
    m = _collect(f"sqlite:///{_db(tmp_path, populate=False)}")
    assert m["job_cohort_outcomes"]["failed_share_of_finished"]["value"] is None
    assert "zero denominator" in m["job_cohort_outcomes"]["failed_share_of_finished"]["reason"]
    assert m["job_latency_end_to_end_created_to_completed"]["by_job_type"] == {}
    assert m["action_latency_approved_to_submitted"]["reported"] is False
    assert m["job_queue_gauge"]["oldest_due_age_s"] is None and m["outreach_action_gauge"]["oldest_pending_review_age_s"] is None
    far = _collect(f"sqlite:///{_db(tmp_path)}", hours=0.001)
    assert far["job_cohort_outcomes"]["created_n"] == 0 and far["outreach_action_cohort_outcomes"]["created_n"] == 0


def test_connection_is_read_only_and_file_untouched(tmp_path):
    path = _db(tmp_path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    eng, _ = ops.open_readonly_engine(f"sqlite:///{path}")
    for stmt in ("DELETE FROM jobs", "UPDATE outreach_actions SET state='x'", "CREATE TABLE t (x int)"):
        with ops.begin_readonly(eng) as conn:
            with pytest.raises(Exception):
                conn.execute(text(stmt))
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_refusals_and_cli_output_has_no_customer_text(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="non-loopback"):
        ops.open_readonly_engine("postgresql://u:p@db.example.invalid:5432/x")
    with pytest.raises(ValueError, match="does not exist"):
        ops.open_readonly_engine(f"sqlite:///{tmp_path}/missing.db")
    path = _db(tmp_path)
    monkeypatch.setenv("OPS_DB_URL", f"sqlite:///{path}")
    out = tmp_path / "out"
    assert ops.main(["--now", "2026-12-01T12:00:00Z", "--out-dir", str(out)]) == 0
    js, md = (out / "ops_report.json").read_text(), (out / "ops_report.md").read_text()
    assert fx.CANARY not in js and fx.CANARY not in md and str(path) not in js and str(path) not in md
    assert json.loads(js)["run_status"] == "complete"
    monkeypatch.delenv("OPS_DB_URL")
    assert ops.main(["--out-dir", str(out)]) == 2


@pytest.mark.skipif(not ADMIN, reason="set OPS_MEASURE_PG_ADMIN_URL to a disposable local PostgreSQL")
def test_postgres_known_answers_and_read_only():
    name = "ops_measure_" + uuid.uuid4().hex[:10]
    admin = create_engine(make_url(ADMIN).set(drivername="postgresql+psycopg2"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        url = make_url(ADMIN).set(database=name, drivername="postgresql+psycopg2").render_as_string(hide_password=False)
        fx.make_schema(url)
        fx.load_known(url)
        eng, info = ops.open_readonly_engine(url)
        assert info["dialect"] == "postgresql"
        args = type("A", (), {"min_n": 20, "max_rows": 200000, "stuck_after_s": 300})()
        with ops.begin_readonly(eng) as conn:
            assert conn.execute(text("SHOW transaction_read_only")).scalar() == "on"
            res = ops.collect(conn, fx.FIXED_NOW, fx.FIXED_NOW - ops.timedelta(hours=24), fx.FIXED_NOW, args)
        assert_known_answers({m["id"]: m for m in res})
        with ops.begin_readonly(eng) as conn:
            with pytest.raises(Exception, match="read-only"):
                conn.execute(text("DELETE FROM jobs"))
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_postgres_uses_the_validated_target(monkeypatch):
    for key in ("PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PGHOST", "db.example.invalid")
    with pytest.raises(ValueError, match="non-loopback"):
        ops.open_readonly_engine("postgresql:///metrics")
    with pytest.raises(ValueError, match="only once"):
        ops.open_readonly_engine("postgresql://127.0.0.1/metrics?host=db.example.invalid")
    # Inspect the arguments sent to SQLAlchemy; no connection is opened.
    monkeypatch.setattr(ops, "create_engine", lambda url, connect_args: connect_args)
    args, info = ops.open_readonly_engine("postgresql:///metrics", allow_remote=True)
    assert args["host"] == "db.example.invalid" and "REMOTE" in info["target"]
    args, info = ops.open_readonly_engine("postgresql:///metrics?host=/var/run/postgresql")
    assert args["host"] == "/var/run/postgresql" and info["target"] == "local"
    args, info = ops.open_readonly_engine("postgresql://127.0.0.1/metrics")
    assert args["host"] == "127.0.0.1" and info["target"] == "local"


@pytest.mark.parametrize("key", ["PGHOSTADDR", "PGSERVICE"])
def test_postgres_refuses_indirect_routing(monkeypatch, key):
    monkeypatch.setenv(key, "fixture")
    with pytest.raises(ValueError, match="unsupported"):
        ops.open_readonly_engine("postgresql://127.0.0.1/metrics")


@pytest.mark.parametrize("cap", [22, 23, 24])
def test_submitted_action_latency_row_cap(tmp_path, cap):
    metric = _collect(f"sqlite:///{_db(tmp_path)}", max_rows=cap)["action_latency_approved_to_submitted"]
    assert metric["truncated_at_max_rows"] is (cap < 23)
    if cap < 23:
        assert metric["reported"] is False and "--max-rows" in metric["reason"]
        assert "p50" not in metric and "p95" not in metric
    else:
        assert (metric["n"], metric["p50"], metric["p95"]) == (22, 11, 21)
