"""Export contacts as the CSV the external bulk mail sender expects.

The mailer at ``../mailing/application_mail_sender_new3yr.py`` reads a CSV with
this exact header (see its ``csv.DictReader`` mapping):

    Email,Name,Pronounce,Requirement,Company,Index,Last_Status,Notes,CC,
    Date_YYYY-MM-DD,Last_Sent_At,Sent_Via

This module does NOT touch the existing ``export csv`` / ``export xlsx``
commands. It is a separate, purpose-built export with three guarantees:

  1. every email is exported at most once, ever — the DB remembers what was
     already written (``mail_exported_contacts``) and any email already sitting
     in an existing mailer CSV is skipped too, so running the command in the
     morning and again in the evening never duplicates a contact;
  2. every run writes a NEW file — ``dec_04_2026.csv``, then
     ``dec_04_2026_B.csv``, ``dec_04_2026_C.csv`` ... nothing is overwritten;
  3. the write is atomic — a partial CSV is never left for the mailer to read.

Optional ``since`` selects only rows whose send time (or first-seen time for
unsent contacts) is at/after a timestamp, which is useful when you know a
batch landed mid-day and want just those contacts.
"""

from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from ..settings import Settings
from ..storage.db import Repository

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_NON_HUMAN = {
    "admin", "apply", "career", "careers", "contact", "hello", "hr", "hr2",
    "info", "jobs", "mail", "recruiter", "recruitment", "support", "talent",
    "team", "work",
}
_STATUS = {
    "sent": "SENT",
    "approved": "APPROVED",
    "pending": "PENDING",
    "failed": "FAILED",
    "skipped": "SKIPPED",
}


@dataclass
class ExportResult:
    path: Path
    rows: int
    since: str
    dry_run: bool


def header(today: date) -> list[str]:
    return [
        "Email", "Name", "Pronounce", "Requirement", "Company", "Index",
        "Last_Status", "Notes", "CC", f"Date_{today.isoformat()}",
        "Last_Sent_At", "Sent_Via",
    ]


def next_export_path(directory: Path, today: date) -> Path:
    """First free CSV for today: name.csv, name_B.csv, name_C.csv, ..."""
    base = f"{today.strftime('%b').lower()}_{today.day:02d}_{today.year}"
    candidate = directory / f"{base}.csv"
    n = 1
    while candidate.exists():
        tag = chr(ord("A") + n) if n < 26 else str(n + 1)
        candidate = directory / f"{base}_{tag}.csv"
        n += 1
    return candidate


def read_mailer_state(directory: Path) -> dict[str, dict[str, str]]:
    """Emails already present in the mailer's CSVs (/latest file wins).

    The bulk sender keeps status in its own CSVs. Without this check an email
    sent from ``dec_02_2026.csv`` would look brand-new in a freshly exported
    file and could be sent twice.
    """
    state: dict[str, dict[str, str]] = {}
    for path in sorted(directory.glob("*.csv")):
        try:
            with open(path, newline="", encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    email = (row.get("Email") or "").strip().lower()
                    if "@" in email:
                        state[email] = row
        except (OSError, csv.Error, UnicodeDecodeError):  # noqa: PERF203
            continue                      # one broken file must not kill the export
    return state


def normalize_since(value: str) -> str:
    """Accept '2026-12-04 09:00' / ISO and return a comparable ISO string."""
    text = value.strip().replace(" ", "T")
    if len(text) == 10:
        text += "T00:00:00"
    elif len(text) == 16:
        text += ":00"
    return text


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _timestamp(value: Any) -> str:
    """SQLite stores 'YYYY-MM-DDTHH:MM:SS'; the CSV uses a space and no seconds."""
    return _clean(value).replace("T", " ")[:16]


def _name(row: Any, fallback: str) -> str:
    author = _clean(row["author"])
    first = author.split()[0] if author else ""
    if not first.isalpha() or first.lower() in _NON_HUMAN:
        return fallback
    return first[:40]


def _company(row: Any, email: str) -> str:
    company = _clean(row["company"])
    if company:
        return company[:80]
    domain = email.split("@", 1)[1].split(".", 1)[0] if "@" in email else ""
    return (domain[:1].upper() + domain[1:]) if domain else ""


def _cc(context: str, email: str) -> str:
    for found in _EMAIL_RE.findall(context or ""):
        if found.lower() != email.lower():
            return found
    return ""


def format_row(row: Any, index: int, cfg: Any) -> tuple[Any, ...]:
    """Build one CSV row from a repository join row."""
    email = _clean(row["email"]).lower()
    status = _STATUS.get(str(row["mail_status"] or "").lower(), "")
    sent = _timestamp(row["sent_at"])
    notes = _clean(row["context"])[:200]
    requirement = _clean(row["requirements"]) or _clean(row["roles"])
    return (
        email,
        _name(row, cfg.default_name),
        "",                                   # Pronounce
        requirement[:300],
        _company(row, email),
        index,
        status,
        notes,
        _cc(notes, email),
        f"{status} {sent}" if sent else "",
        sent,
        cfg.sent_via if sent else "",
    )


def select_rows(
    repo: Repository,
    cfg: Any,
    profile_email: str,
    *,
    since: str = "",
    limit: int | None = None,
    include_exported: bool = False,
    only_sent: bool = False,
    mailer_state: dict[str, dict[str, str]] | None = None,
    today: date | None = None,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Pick unique, not-yet-exported contacts and format them for the mailer."""
    today = today or date.today()
    already = (set() if include_exported else
               repo.exported_emails() | set(mailer_state or {}))
    seen: set[str] = set()
    rows: list[tuple[Any, ...]] = []
    for contact in repo.mail_export_candidates():
        email = _clean(contact["email"]).lower()
        if not email or "@" not in email:
            continue
        if email in seen or email == profile_email.lower() or email in already:
            continue
        if only_sent and not contact["sent_at"]:
            continue
        if since:
            stamp = _timestamp(contact["sent_at"] or contact["first_seen"]).replace(" ", "T")
            if not stamp or stamp < since:
                continue
        seen.add(email)
        rows.append(format_row(contact, len(rows) + 1, cfg))
        if limit and len(rows) >= limit:
            break
    return header(today), rows


def _write_csv(path: Path, cols: list[str], rows: list[tuple[Any, ...]]) -> None:
    """Write via a sibling temp file so the mailer never sees a half-written CSV."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(cols)
        writer.writerows(rows)
    os.replace(tmp, path)


def export_mail_csv(
    repo: Repository,
    settings: Settings,
    profile_email: str,
    *,
    since: str = "",
    limit: int | None = None,
    include_exported: bool = False,
    only_sent: bool = False,
    dry_run: bool = False,
    directory: str | Path | None = None,
    today: date | None = None,
) -> ExportResult:
    """Write a fresh, deduplicated mail-ready CSV and record it in the DB."""
    cfg = settings.mail_export
    out_dir = Path(directory) if directory else settings.path(cfg.export_dir)
    today = today or date.today()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = next_export_path(out_dir, today)
    cols, rows = select_rows(
        repo, cfg, profile_email, since=since, limit=limit,
        include_exported=include_exported, only_sent=only_sent,
        mailer_state={} if include_exported else read_mailer_state(out_dir), today=today,
    )
    if dry_run:
        return ExportResult(path, len(rows), since, True)

    run_id = repo.start_mail_export(path.name, str(path))
    try:
        _write_csv(path, cols, rows)
        repo.record_mail_exported(run_id, [str(r[0]) for r in rows])
        repo.finish_mail_export(run_id, len(rows))
    except Exception:
        # The run row stays as an audit record; no half-written file remains.
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return ExportResult(path, len(rows), since, False)
