"""Naukri-only job/attempt table.

Separate from LinkedIn's `jobs` table so one platform's runs can never
overwrite another's. Uses the shared Repository connection, so it works with
both SQLite and the optional PostgreSQL backend.
"""

from __future__ import annotations

from typing import Any

from ..domain.models import Job
from ..storage.db import Repository

TABLE = "naukri_jobs"


def ensure_table(repo: Repository) -> None:
    """Create the platform table on first use (idempotent, both backends)."""
    repo.conn.execute(
        f"""CREATE TABLE IF NOT EXISTS {TABLE}(
            job_id TEXT PRIMARY KEY, title TEXT, company TEXT, location TEXT,
            url TEXT, description TEXT, score REAL, status TEXT, reason TEXT,
            external_url TEXT, query TEXT, first_seen TEXT, applied_at TEXT)"""
    )
    repo.conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{TABLE}_status ON {TABLE}(status)"
    )
    repo.conn.commit()


def is_final(repo: Repository, job_id: str, dry_run: bool) -> bool:
    row = repo.conn.execute(
        f"SELECT status FROM {TABLE} WHERE job_id=?", (job_id,)).fetchone()
    if row is None:
        return False
    status = row["status"]
    if status in ("applied", "skipped", "external", "failed"):
        return True
    return bool(dry_run and status == "dry_run_ok")


def upsert(repo: Repository, job: Job, query: str, score: float | None = None) -> None:
    repo.conn.execute(
        f"""INSERT OR IGNORE INTO {TABLE}(job_id,title,company,location,url,description,
                score,status,query,first_seen)
            VALUES(?,?,?,?,?,?,?,'seen',?,?)""",
        (job.job_id, job.title, job.company, job.location, job.url, job.description,
         score, query, _now()))
    if score is not None:
        repo.conn.execute(f"UPDATE {TABLE} SET score=? WHERE job_id=?", (score, job.job_id))
    repo.conn.commit()


def set_status(repo: Repository, job_id: str, status: str, reason: str = "",
               external_url: str = "") -> None:
    from datetime import datetime
    applied_at = datetime.now().isoformat(timespec="seconds") if status in ("applied", "dry_run_ok") else None
    repo.conn.execute(
        f"""UPDATE {TABLE} SET status=?, reason=?, external_url=?,
               applied_at=COALESCE(?, applied_at) WHERE job_id=?""",
        (status, reason, external_url, applied_at, job_id))
    repo.conn.commit()


def count_applied_today(repo: Repository) -> int:
    from datetime import datetime
    today = datetime.now().strftime("%Y-%m-%d")
    return repo.conn.execute(
        f"SELECT COUNT(*) FROM {TABLE} WHERE status IN ('applied','dry_run_ok') "
        "AND substr(applied_at,1,10)=?", (today,)).fetchone()[0]


def count_company_today(repo: Repository, company: str) -> int:
    """Applied or queued jobs for one company today (the 2-per-company cap)."""
    from datetime import datetime
    today = datetime.now().strftime("%Y-%m-%d")
    return repo.conn.execute(
        f"""SELECT COUNT(*) FROM {TABLE}
            WHERE lower(company)=? AND status IN ('seen','applied','dry_run_ok')
              AND substr(first_seen,1,10)=?""", (company.lower(), today)).fetchone()[0]


def similar_exists(repo: Repository, title: str, company: str, location: str) -> bool:
    """Catch the same listing posted by multiple consultancies."""
    return repo.conn.execute(
        f"""SELECT 1 FROM {TABLE} WHERE lower(title)=? AND lower(company)=?
              AND lower(location)=? LIMIT 1""",
        (title.lower(), company.lower(), location.lower())).fetchone() is not None


def recent_by_status(repo: Repository, since: str) -> list[Any]:
    return repo.conn.execute(
        f"""SELECT status, COUNT(*) AS n FROM {TABLE}
            WHERE substr(COALESCE(applied_at, first_seen),1,10) >= ?
            GROUP BY status""", (since,)).fetchall()


def _now() -> str:
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")
