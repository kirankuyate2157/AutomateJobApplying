"""SQLite repository: the single source of truth for everything JobPilot learns.

WHY SQLite instead of the legacy CSV files:
  * atomic writes (the legacy mail CSV update silently lost status)
  * dedupe via UNIQUE constraints instead of loading whole files into sets
  * easy queries ("applied today", "yield per search")
  * still exportable to CSV/Excel any time (see reporting/exporters.py)

MIGRATIONS are append-only: never edit an old entry, add a new one. The schema
version is stored in PRAGMA user_version so upgrades are automatic.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

from ..domain.models import Job

log = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    # ---- v1 -------------------------------------------------------------- #
    """
    CREATE TABLE jobs(
        job_id TEXT PRIMARY KEY, title TEXT, company TEXT, location TEXT, work_style TEXT,
        url TEXT, description TEXT, hr_name TEXT, hr_link TEXT, posted_at TEXT,
        query TEXT, score REAL, status TEXT NOT NULL DEFAULT 'seen', reason TEXT,
        resume TEXT, external_url TEXT, first_seen TEXT, applied_at TEXT);
    CREATE INDEX idx_jobs_status ON jobs(status);

    CREATE TABLE questions(
        key TEXT PRIMARY KEY, text TEXT, qtype TEXT, options_json TEXT,
        answer TEXT, source TEXT, confidence REAL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
        times_seen INTEGER DEFAULT 1, first_seen TEXT, last_seen TEXT);

    CREATE TABLE posts(
        post_id TEXT PRIMARY KEY, url TEXT, author TEXT, text TEXT, posted_text TEXT,
        query TEXT, is_hiring INTEGER, hiring_score INTEGER, roles TEXT, first_seen TEXT);

    CREATE TABLE contacts(
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, value TEXT NOT NULL,
        source_type TEXT, source_id TEXT, context TEXT, first_seen TEXT,
        UNIQUE(kind, value));

    CREATE TABLE mail_queue(
        id INTEGER PRIMARY KEY AUTOINCREMENT, to_email TEXT NOT NULL UNIQUE,
        subject TEXT, body_text TEXT, body_html TEXT, resume_path TEXT,
        status TEXT NOT NULL DEFAULT 'pending', source_type TEXT, source_id TEXT,
        error TEXT, created_at TEXT, sent_at TEXT);

    CREATE TABLE search_stats(
        key TEXT PRIMARY KEY, seen INTEGER DEFAULT 0, applied INTEGER DEFAULT 0,
        runs INTEGER DEFAULT 0, last_run TEXT);

    CREATE TABLE runs(
        id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT,
        dry_run INTEGER, applied INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
        failed INTEGER DEFAULT 0, review INTEGER DEFAULT 0, notes TEXT);
    """,
    # ---- v2 : hiring-post company + requirements -------------------------- #
    """
    ALTER TABLE posts ADD COLUMN company TEXT;
    ALTER TABLE posts ADD COLUMN requirements TEXT;
    """,
    # ---- v3 : outreach automation tables ---------------------------------- #
    """
    CREATE TABLE outreach_contacts(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,                      -- connection | dm | followup | referral
        value TEXT NOT NULL,                     -- email | linkedin profile url | phone
        name TEXT,
        company TEXT,
        role TEXT,
        source_type TEXT,                        -- post | feed | jobs | manual
        source_id TEXT,                          -- post_id or job_id
        experiment_id TEXT,                      -- A/B test group
        variant INTEGER,                         -- 1, 2, 3...
        status TEXT NOT NULL DEFAULT 'pending',  -- pending | sent | responded | failed | skipped
        first_seen TEXT,
        last_contacted TEXT,
        times_contacted INTEGER DEFAULT 0,
        next_contact_due TEXT,                   -- next follow-up due date
        UNIQUE(kind, value));
    CREATE INDEX idx_outreach_contacts_status ON outreach_contacts(status);
    CREATE INDEX idx_outreach_contacts_due ON outreach_contacts(next_contact_due);

    CREATE TABLE outreach_messages(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contact_id INTEGER NOT NULL,
        kind TEXT NOT NULL,                      -- connection | dm | followup | referral
        variant INTEGER,
        subject TEXT,
        body_text TEXT,
        body_html TEXT,
        status TEXT NOT NULL DEFAULT 'pending',  -- pending | sent | delivered | failed
        sent_at TEXT,
        error TEXT,
        FOREIGN KEY(contact_id) REFERENCES outreach_contacts(id));

    CREATE TABLE outreach_campaigns(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL,                      -- connection | dm | followup | referral
        daily_cap INTEGER DEFAULT 20,
        sent_today INTEGER DEFAULT 0,
        last_run TEXT,
        status TEXT NOT NULL DEFAULT 'active');
    """,
    # ---- v4 : mail-ready CSV export tracking (fresh databases) ----------- #
    """
    CREATE TABLE mail_export_runs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_name TEXT NOT NULL,
        path TEXT NOT NULL,
        rows INTEGER NOT NULL DEFAULT 0,
        started_at TEXT, finished_at TEXT);
    CREATE TABLE mail_exported_contacts(
        email TEXT PRIMARY KEY,
        export_id INTEGER NOT NULL,
        exported_at TEXT);
    CREATE INDEX idx_mail_exported_contacts_run ON mail_exported_contacts(export_id);
    """,
    # ---- v5 : same tables, idempotent (DBs already at v4 from other branches)
    """
    CREATE TABLE IF NOT EXISTS mail_export_runs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_name TEXT NOT NULL,
        path TEXT NOT NULL,
        rows INTEGER NOT NULL DEFAULT 0,
        started_at TEXT, finished_at TEXT);
    CREATE TABLE IF NOT EXISTS mail_exported_contacts(
        email TEXT PRIMARY KEY,
        export_id INTEGER NOT NULL,
        exported_at TEXT);
    CREATE INDEX IF NOT EXISTS idx_mail_exported_contacts_run
        ON mail_exported_contacts(export_id);
    """,
    # ---- v6 : first-class contact metadata (additive; nothing dropped) --- #
    """
    ALTER TABLE contacts ADD COLUMN value_key TEXT;
    ALTER TABLE contacts ADD COLUMN display_name TEXT;
    ALTER TABLE contacts ADD COLUMN company TEXT;
    ALTER TABLE contacts ADD COLUMN role TEXT;
    ALTER TABLE contacts ADD COLUMN requirements TEXT;
    ALTER TABLE contacts ADD COLUMN last_seen TEXT;
    ALTER TABLE contacts ADD COLUMN times_seen INTEGER DEFAULT 1;

    CREATE INDEX IF NOT EXISTS idx_contacts_kind ON contacts(kind);
    CREATE INDEX IF NOT EXISTS idx_contacts_first_seen ON contacts(first_seen);
    CREATE INDEX IF NOT EXISTS idx_contacts_source ON contacts(source_type, source_id);
    CREATE INDEX IF NOT EXISTS idx_contacts_value_key ON contacts(value_key);

    -- Backfill from the post/job the contact came from. Existing rows keep
    -- their original kind/value/source/first_seen; only new columns are set.
    UPDATE contacts SET
        value_key = lower(value),
        last_seen = first_seen,
        display_name = COALESCE(
            (SELECT p.author FROM posts p WHERE contacts.source_type='post' AND p.post_id=contacts.source_id),
            (SELECT j.hr_name FROM jobs j WHERE contacts.source_type='job' AND j.job_id=contacts.source_id), ''),
        company = COALESCE(
            (SELECT p.company FROM posts p WHERE contacts.source_type='post' AND p.post_id=contacts.source_id),
            (SELECT j.company FROM jobs j WHERE contacts.source_type='job' AND j.job_id=contacts.source_id), ''),
        role = COALESCE(
            (SELECT p.roles FROM posts p WHERE contacts.source_type='post' AND p.post_id=contacts.source_id),
            (SELECT j.title FROM jobs j WHERE contacts.source_type='job' AND j.job_id=contacts.source_id), ''),
        requirements = COALESCE(
            (SELECT p.requirements FROM posts p WHERE contacts.source_type='post' AND p.post_id=contacts.source_id), '', '')
    WHERE value_key IS NULL;
    """,
    # ---- v7 : Naukri-only profile refresh log (separate table) ----------- #
    """
    CREATE TABLE IF NOT EXISTS naukri_profile_updates(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        updated_at TEXT,
        headline TEXT,
        resume_path TEXT,
        success INTEGER DEFAULT 1,
        error TEXT);
    CREATE INDEX IF NOT EXISTS idx_naukri_profile_updates_at
        ON naukri_profile_updates(updated_at);
    """,
    # ---- v8 : Naukri-only job/attempt table (separate from jobs) --------- #
    """
    CREATE TABLE IF NOT EXISTS naukri_jobs(
        job_id TEXT PRIMARY KEY, title TEXT, company TEXT, location TEXT,
        url TEXT, description TEXT, score REAL, status TEXT, reason TEXT,
        external_url TEXT, query TEXT, first_seen TEXT, applied_at TEXT);
    CREATE INDEX IF NOT EXISTS idx_naukri_jobs_status ON naukri_jobs(status);
    """,
    # ---- v9+ : add new migrations below, never edit the ones above ------- #
]

# jobs in these states are never reconsidered (dry_run_ok is handled specially)
FINAL_STATUSES = ("applied", "skipped", "external", "failed")
EXPORTABLE_TABLES = ("jobs", "questions", "posts", "contacts", "mail_queue", "search_stats", "runs",
                     "outreach_contacts", "outreach_messages", "outreach_campaigns",
                     "mail_export_runs", "mail_exported_contacts", "naukri_profile_updates",
                     "naukri_jobs")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def _clip_text(value: Any, limit: int = 300) -> str:
    """Single-line, bounded text for contact metadata columns."""
    return " ".join(str(value or "").split())[:limit]


class Repository:
    def __init__(self, path: str | Path | Any):
        if hasattr(path, "executescript") and hasattr(path, "execute"):
            # A PgConnection (or compatible adapter): no filesystem work.
            self.conn = path
        else:
            if str(path) != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(path), check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")   # UI reads while the bot writes
        self._migrate()

    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            self.conn.executescript(sql)
            self.conn.execute(f"PRAGMA user_version = {i}")
        self.conn.commit()
        self._ensure_contact_value_index()

    def _ensure_contact_value_index(self) -> None:
        """Case-insensitive uniqueness, but never break a DB that has variants.

        Adding a UNIQUE constraint normally requires rebuilding the table.
        An expression index gives the same protection without touching data —
        if older rows already contain case variants, we skip it and log rather
        than failing the whole migration.
        """
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' "
                             "AND name='uq_contacts_kind_value_key'").fetchone():
            return
        clash = self.conn.execute(
            "SELECT 1 FROM contacts GROUP BY kind, lower(value) HAVING COUNT(*) > 1 LIMIT 1"
        ).fetchone()
        if clash:
            log.warning("case-variant contacts exist; skipped unique value index")
            return
        self.conn.execute("CREATE UNIQUE INDEX uq_contacts_kind_value_key "
                          "ON contacts(kind, lower(value))")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ jobs
    def upsert_job(self, job: Job, query: str = "", score: float | None = None) -> None:
        """Insert a job or refresh its scraped fields. Never resets its status."""
        self.conn.execute(
            """INSERT INTO jobs(job_id,title,company,location,work_style,url,description,hr_name,
                                hr_link,posted_at,query,score,status,first_seen)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'seen', ?)
               ON CONFLICT(job_id) DO UPDATE SET title=excluded.title, company=excluded.company,
                 location=excluded.location, work_style=excluded.work_style,
                 description=excluded.description, hr_name=excluded.hr_name,
                 hr_link=excluded.hr_link, score=COALESCE(excluded.score, jobs.score)""",
            (job.job_id, job.title, job.company, job.location, job.work_style, job.url,
             job.description, job.hr_name, job.hr_link,
             job.posted_at.isoformat(timespec="seconds") if job.posted_at else None,
             query or job.query, score, _now()))
        self.conn.commit()

    def set_job_status(self, job_id: str, status: str, reason: str = "",
                       resume: str = "", external_url: str = "") -> None:
        applied_at = _now() if status in ("applied", "dry_run_ok") else None
        self.conn.execute(
            """UPDATE jobs SET status=?, reason=?, resume=COALESCE(NULLIF(?,''),resume),
                      external_url=COALESCE(NULLIF(?,''),external_url),
                      applied_at=COALESCE(?, applied_at) WHERE job_id=?""",
            (status, reason, resume, external_url, applied_at, job_id))
        self.conn.commit()

    def job_status(self, job_id: str) -> str | None:
        row = self.conn.execute("SELECT status FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return row["status"] if row else None

    def job_is_final(self, job_id: str, dry_run: bool) -> bool:
        """True if we must not touch this job again.

        WHY dry_run_ok is conditional: a dry run should not re-do the same jobs
        over and over, but once you go live those jobs must become eligible.
        'needs_review' is never final: it is retried after you answer the
        pending questions.
        """
        status = self.job_status(job_id)
        if status is None:
            return False
        return status in FINAL_STATUSES or (dry_run and status == "dry_run_ok")

    def count_applied_today(self) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE status='applied' AND substr(applied_at,1,10)=?",
            (_today(),)).fetchone()[0]

    def import_applied(self, job_id: str, title: str, company: str, url: str,
                       applied_at: str, status: str = "applied", external_url: str = "") -> bool:
        """Used by legacy import so old applications are never re-applied."""
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO jobs(job_id,title,company,url,status,applied_at,external_url,first_seen)
               VALUES(?,?,?,?,?,?,?,?)""",
            (job_id, title, company, url, status, applied_at, external_url, _now()))
        self.conn.commit()
        return cur.rowcount > 0

    def jobs_by_status(self, status: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM jobs WHERE status=?", (status,)).fetchall()

    # ------------------------------------------------------------- questions
    def get_question(self, key: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM questions WHERE key=?", (key,)).fetchone()

    def record_question(self, key: str, text: str, qtype: str, options: list[str],
                        answer: str | None, source: str, confidence: float, status: str) -> None:
        """Log that a question was seen (and how it was answered).

        Precedence rules (decided in Python for readability):
          * a user-provided answer is never overwritten
          * a legacy suggestion is kept while the question is still unanswered
        """
        old = self.get_question(key)
        now = _now()
        if old is None:
            self.conn.execute(
                """INSERT INTO questions(key,text,qtype,options_json,answer,source,confidence,status,
                                         times_seen,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,1,?,?)""",
                (key, text, qtype, json.dumps(options), answer, source, confidence, status, now, now))
        else:
            if old["status"] == "user" or (old["status"] == "legacy" and status == "pending"):
                answer, source, confidence, status = (old["answer"], old["source"],
                                                      old["confidence"], old["status"])
            self.conn.execute(
                """UPDATE questions SET text=?, qtype=?, options_json=?, answer=?, source=?,
                          confidence=?, status=?, times_seen=times_seen+1, last_seen=? WHERE key=?""",
                (text, qtype, json.dumps(options), answer, source, confidence, status, now, key))
        self.conn.commit()

    def set_user_answer(self, key: str, answer: str) -> bool:
        cur = self.conn.execute(
            "UPDATE questions SET answer=?, source='user', confidence=1.0, status='user' WHERE key=?",
            (answer, key))
        self.conn.commit()
        return cur.rowcount > 0

    def list_questions(self, status: str | None = None) -> list[sqlite3.Row]:
        if status:
            return self.conn.execute(
                "SELECT * FROM questions WHERE status=? ORDER BY times_seen DESC", (status,)).fetchall()
        return self.conn.execute("SELECT * FROM questions ORDER BY times_seen DESC").fetchall()

    def promote_legacy(self) -> int:
        """Accept all imported legacy answers as user-approved."""
        cur = self.conn.execute(
            "UPDATE questions SET status='user', source='user', confidence=1.0 "
            "WHERE status='legacy' AND answer IS NOT NULL AND answer<>''")
        self.conn.commit()
        return cur.rowcount

    # ----------------------------------------------------------------- posts
    def add_post(self, post_id: str, url: str, author: str, text: str, posted_text: str,
                 query: str, is_hiring: bool, hiring_score: int, roles: Iterable[str],
                 company: str = "", requirements: str = "") -> bool:
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO posts(post_id,url,author,text,posted_text,query,is_hiring,
                                           hiring_score,roles,company,requirements,first_seen)
                                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (post_id, url, author, text, posted_text, query, int(is_hiring), hiring_score,
             ", ".join(roles), company, requirements, _now()))
        self.conn.commit()
        return cur.rowcount > 0

    def post_known(self, post_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM posts WHERE post_id=?", (post_id,)).fetchone() is not None

    # -------------------------------------------------------------- contacts
    def add_contact(self, kind: str, value: str, source_type: str, source_id: str,
                    context: str = "", display_name: str = "", company: str = "",
                    role: str = "", requirements: str = "") -> bool:
        """Returns True only for brand-new contacts; repeats refresh their metadata."""
        now = _now()
        name, company, role, need = (_clip_text(v) for v in
                                     (display_name, company, role, requirements))
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO contacts(kind,value,value_key,source_type,source_id,context,
                    first_seen,last_seen,times_seen,display_name,company,role,requirements)
               VALUES(?,?,?,?,?,?,?,?,1,?,?,?,?)""",
            (kind, value, value.lower(), source_type, source_id, _clip_text(context),
             now, now, name, company, role, need))
        if cur.rowcount == 0:
            self.conn.execute(
                """UPDATE contacts SET last_seen=?, times_seen=times_seen+1,
                      display_name=COALESCE(NULLIF(display_name,''), ?),
                      company=COALESCE(NULLIF(company,''), ?),
                      role=COALESCE(NULLIF(role,''), ?),
                      requirements=COALESCE(NULLIF(requirements,''), ?)
                   WHERE kind=? AND value=?""",
                (now, name, company, role, need, kind, value))
        self.conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------------ mail
    def queue_mail(self, to_email: str, subject: str, body_text: str, body_html: str,
                   resume_path: str, source_type: str, source_id: str, status: str = "pending") -> bool:
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO mail_queue(to_email,subject,body_text,body_html,resume_path,
                                                status,source_type,source_id,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (to_email, subject, body_text, body_html, resume_path, status, source_type, source_id, _now()))
        self.conn.commit()
        return cur.rowcount > 0

    def mail_batch(self, statuses: Iterable[str], limit: int) -> list[sqlite3.Row]:
        marks = ",".join("?" * len(list(statuses := list(statuses))))
        return self.conn.execute(
            f"SELECT * FROM mail_queue WHERE status IN ({marks}) ORDER BY id LIMIT ?",
            (*statuses, limit)).fetchall()

    def mark_mail(self, mail_id: int, status: str, error: str = "") -> None:
        self.conn.execute(
            "UPDATE mail_queue SET status=?, error=?, sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END WHERE id=?",
            (status, error, status, _now(), mail_id))
        self.conn.commit()

    def approve_pending_mail(self) -> int:
        cur = self.conn.execute("UPDATE mail_queue SET status='approved' WHERE status='pending'")
        self.conn.commit()
        return cur.rowcount

    def count_mail_sent_today(self) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM mail_queue WHERE status='sent' AND substr(sent_at,1,10)=?",
            (_today(),)).fetchone()[0]

    def count_mail_to_domain_today(self, domain: str) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM mail_queue WHERE status='sent' AND substr(sent_at,1,10)=? "
            "AND lower(to_email) LIKE ?", (_today(), f"%@{domain.lower()}")).fetchone()[0]

    # ---------------------------------------------------------- search stats
    def record_search(self, key: str, seen: int, applied: int) -> None:
        self.conn.execute(
            """INSERT INTO search_stats(key,seen,applied,runs,last_run) VALUES(?,?,?,1,?)
               ON CONFLICT(key) DO UPDATE SET seen=seen+excluded.seen, applied=applied+excluded.applied,
                 runs=runs+1, last_run=excluded.last_run""", (key, seen, applied, _now()))
        self.conn.commit()

    def search_stats(self) -> dict[str, tuple[int, int, int]]:
        rows = self.conn.execute("SELECT key,seen,applied,runs FROM search_stats").fetchall()
        return {r["key"]: (r["seen"], r["applied"], r["runs"]) for r in rows}

    # ------------------------------------------------------------------ runs
    def start_run(self, dry_run: bool) -> int:
        cur = self.conn.execute("INSERT INTO runs(started_at,dry_run) VALUES(?,?)", (_now(), int(dry_run)))
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, applied: int, skipped: int, failed: int,
                   review: int, notes: str = "") -> None:
        self.conn.execute(
            "UPDATE runs SET finished_at=?, applied=?, skipped=?, failed=?, review=?, notes=? WHERE id=?",
            (_now(), applied, skipped, failed, review, notes, run_id))
        self.conn.commit()

    # ------------------------------------------------- outreach drafting helpers
    def unmailed_email_contacts(self) -> list[sqlite3.Row]:
        """Email contacts that have no mail_queue row yet (i.e. still to be drafted)."""
        return self.conn.execute(
            """SELECT c.value, c.source_type, c.source_id FROM contacts c
               LEFT JOIN mail_queue m ON m.to_email = c.value
               WHERE c.kind='email' AND m.id IS NULL ORDER BY c.id""").fetchall()

    # ------------------------------------------------------- mail CSV exports
    def start_mail_export(self, file_name: str, path: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO mail_export_runs(file_name,path,started_at) VALUES(?,?,?)",
            (file_name, path, _now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_mail_export(self, export_id: int, rows: int) -> None:
        self.conn.execute(
            "UPDATE mail_export_runs SET rows=?, finished_at=? WHERE id=?",
            (rows, _now(), export_id))
        self.conn.commit()

    def exported_emails(self) -> set[str]:
        return {r[0].lower() for r in self.conn.execute("SELECT email FROM mail_exported_contacts")}

    def record_mail_exported(self, export_id: int, emails: Iterable[str]) -> None:
        now = _now()
        self.conn.executemany(
            "INSERT OR IGNORE INTO mail_exported_contacts(email,export_id,exported_at) VALUES(?,?,?)",
            [(e.lower(), export_id, now) for e in emails])
        self.conn.commit()

    def mail_export_candidates(self) -> list[sqlite3.Row]:
        """Contacts enriched with their send status and source post, for CSV export."""
        return self.conn.execute(
            """SELECT c.id, c.value AS email, c.source_type, c.source_id, c.context, c.first_seen,
                      m.status AS mail_status, m.sent_at,
                      COALESCE(NULLIF(c.display_name,''), p.author) AS author,
                      COALESCE(NULLIF(c.company,''), p.company) AS company,
                      COALESCE(NULLIF(c.requirements,''), p.requirements) AS requirements,
                      COALESCE(NULLIF(c.role,''), p.roles) AS roles
               FROM contacts c
               LEFT JOIN mail_queue m ON m.to_email = c.value
               LEFT JOIN posts p ON c.source_type='post' AND p.post_id=c.source_id
               WHERE c.kind='email'
               ORDER BY c.id""").fetchall()

    def all_contacts_export_rows(self) -> list[sqlite3.Row]:
        """Every contact kind with its v6 metadata and source URL."""
        return self.conn.execute(
            """SELECT c.id, c.kind, c.value, c.display_name, c.company, c.role,
                      c.requirements, c.source_type, c.source_id, c.context,
                      c.first_seen, c.last_seen, c.times_seen,
                      COALESCE(p.url, j.url, '') AS source_url
               FROM contacts c
               LEFT JOIN posts p ON c.source_type='post' AND p.post_id=c.source_id
               LEFT JOIN jobs j ON c.source_type='job' AND j.job_id=c.source_id
               ORDER BY c.id""").fetchall()

    # ------------------------------------------------------ Naukri profile log
    def last_profile_update(self) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM naukri_profile_updates ORDER BY updated_at DESC, id DESC LIMIT 1"
        ).fetchone()

    def record_profile_update(self, headline: str, resume_path: str, success: bool,
                              error: str = "") -> None:
        self.conn.execute(
            """INSERT INTO naukri_profile_updates(updated_at,headline,resume_path,success,error)
               VALUES(?,?,?,?,?)""",
            (_now(), headline, resume_path, int(bool(success)), error[:300]))
        self.conn.commit()

    def get_post(self, post_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM posts WHERE post_id=?", (post_id,)).fetchone()

    def get_job(self, job_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()

    # --------------------------------------------------------------- generic
    def fetch_table(self, table: str) -> tuple[list[str], list[tuple[Any, ...]]]:
        """Whitelisted table dump used by exporters and the UI."""
        if table not in EXPORTABLE_TABLES:
            raise ValueError(f"table {table!r} is not exportable")
        cur = self.conn.execute(f"SELECT * FROM {table}")
        cols = [d[0] for d in cur.description]
        return cols, [tuple(r) for r in cur.fetchall()]

    def count(self, table: str, where: str = "1=1", params: tuple = ()) -> int:
        if table not in EXPORTABLE_TABLES:
            raise ValueError(table)
        return self.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0]
