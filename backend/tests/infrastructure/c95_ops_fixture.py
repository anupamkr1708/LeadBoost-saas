"""Synthetic fixture for scripts/c95_ops_measure.py (SaaS). Every filled text column holds a canary so a test can
prove no free text reaches the report. The real schema is created in a SUBPROCESS from the application's models
(DATABASE_URL points at a throw-away in-memory SQLite there), so this process never imports the app's database module.
"""

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import MetaData, create_engine, insert, text

BACKEND = Path(__file__).resolve().parents[2]
CANARY = "CANARY-TEXT-9f3a"
FIXED_NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
SINCE = FIXED_NOW - timedelta(hours=24)
_seq = [0]

_SCHEMA_CODE = r"""
import os, sys
import core.domain.models  # noqa: F401  registers every table
from core.infrastructure.database import Base
from sqlalchemy import create_engine
eng = create_engine(os.environ["OPS_TARGET_URL"])
Base.metadata.create_all(eng)  # whole schema: jobs and outreach_actions have foreign keys to other tables
if os.environ.get("OPS_PRINT_COLUMNS"):
    for t in ("jobs", "outreach_actions"):
        print(t, ",".join(sorted(c.name for c in Base.metadata.tables[t].c)))
"""


def _run_schema(target_url: str, print_columns: bool = False) -> str:
    env = {**os.environ, "DATABASE_URL": "sqlite:///:memory:", "SECRET_KEY": "x" * 32, "ENVIRONMENT": "development",
           "OPS_TARGET_URL": target_url, "PYTHONPATH": str(BACKEND)}
    if print_columns:
        env["OPS_PRINT_COLUMNS"] = "1"
    return subprocess.run([sys.executable, "-c", _SCHEMA_CODE], cwd=BACKEND, env=env, check=True, capture_output=True,
                          text=True).stdout


def make_schema(target_url: str) -> None:
    _run_schema(target_url)


def real_columns() -> dict:
    out = _run_schema("sqlite:///:memory:", print_columns=True)
    return {line.split(" ")[0]: set(line.split(" ")[1].split(",")) for line in out.splitlines() if " " in line
            and line.split(" ")[0] in ("jobs", "outreach_actions")}


def put(conn, meta, tablename, **values):
    tb = meta.tables[tablename]
    row = dict(values)
    for col in tb.c:
        if col.name in row or col.primary_key or col.nullable or col.server_default is not None:
            continue
        _seq[0] += 1
        try:
            py = col.type.python_type
        except NotImplementedError:
            py = str
        if py is str:
            row[col.name] = f"{CANARY}-{_seq[0]}"
        elif py is bool:
            row[col.name] = False
        elif py is int:
            row[col.name] = 1
        elif py is float:
            row[col.name] = 0.0
        elif py is datetime:
            row[col.name] = SINCE
        elif py in (dict, list):
            row[col.name] = {"c": CANARY}
        else:
            raise AssertionError(f"fixture cannot fill {tablename}.{col.name} ({col.type})")
    conn.execute(insert(tb).values(**row))


def load_known(target_url: str) -> None:
    eng = create_engine(target_url)
    meta = MetaData()
    meta.reflect(eng, only=["jobs", "outreach_actions"])
    now = FIXED_NOW
    c = now - timedelta(hours=3)
    with eng.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SET session_replication_role = replica"))

        def job(status, jtype="discovery", created=c, **kw):
            put(conn, meta, "jobs", status=status, job_type=jtype, created_at=created, **kw)

        for i in range(1, 26):  # queue wait i, run time 2i, end-to-end 3i+1 seconds
            claimed = c + timedelta(seconds=i)
            job("SUCCEEDED", available_at=c, claimed_at=claimed, started_at=claimed + timedelta(seconds=1),
                completed_at=claimed + timedelta(seconds=1 + 2 * i), attempt_count=2 if i <= 4 else 1)
        for i in range(3):
            job("SUCCEEDED", "enrich", available_at=c, claimed_at=c + timedelta(seconds=10),
                started_at=c + timedelta(seconds=11), completed_at=c + timedelta(seconds=21), attempt_count=1)
        job("SUCCEEDED", "export", available_at=c, claimed_at=None, started_at=c + timedelta(seconds=5),
            completed_at=c + timedelta(seconds=10), attempt_count=1)                      # NULL claimed_at
        job("SUCCEEDED", "export", available_at=c, claimed_at=c + timedelta(seconds=1),
            started_at=c + timedelta(seconds=9), completed_at=c + timedelta(seconds=4), attempt_count=1)  # negative run time
        for _ in range(2):
            job("FAILED", attempt_count=3, completed_at=c + timedelta(seconds=50))
        job("CANCELLED")
        job("PENDING", available_at=now - timedelta(seconds=500))
        job("PENDING", available_at=now - timedelta(seconds=100))
        job("RETRY_WAIT", available_at=now - timedelta(seconds=50))
        job("RETRY_WAIT", available_at=now + timedelta(seconds=300))
        job("RUNNING", lease_expires_at=now - timedelta(seconds=90), claimed_at=now - timedelta(seconds=400))
        job("CLAIMED", lease_expires_at=now + timedelta(seconds=60), claimed_at=now - timedelta(seconds=5))
        job("SUCCEEDED", created=SINCE - timedelta(hours=1), available_at=SINCE, completed_at=SINCE)   # before window
        job("SUCCEEDED", created=now, available_at=now, completed_at=now)                                # at 'until'

        def act(state, created=c, **kw):
            put(conn, meta, "outreach_actions", state=state, created_at=created, **kw)

        for i in range(1, 23):
            act("submitted", approved_at=c, submitted_at=c + timedelta(seconds=i), dispatch_attempts=2 if i <= 2 else 1)
        act("submitted", approved_at=None, submitted_at=c + timedelta(seconds=9), dispatch_attempts=1)  # NULL approved_at
        for _ in range(3):
            act("dispatch_failed", dispatch_attempts=3)
        act("cancelled")
        act("pending_review", created=now - timedelta(seconds=7200))
        act("pending_review", created=now - timedelta(seconds=60))
        act("approved")
        act("dispatching", created=now - timedelta(seconds=2000), updated_at=now - timedelta(seconds=1000))   # stuck
        act("dispatching", created=now - timedelta(seconds=100), updated_at=None)                              # fresh
        act("dispatching", created=now - timedelta(seconds=4000), updated_at=None)                             # stuck via created_at
    eng.dispose()
