"""Export EVERY contact kind (email, phone, link, short, ATS, LinkedIn job).

``export-mail`` writes the narrow email-only CSV the bulk sender needs. This
module is the companion export for the rest of what the scrapers collected:
all contact types, with the full v6 metadata (company, role, requirements,
display name, first/last seen and sighting count) and the source URL.

Like ``export-mail``, every run writes a NEW file and never overwrites an
earlier one: contacts_2026-12-04.csv, contacts_2026-12-04_B.csv, ... The
existing ``export csv`` / ``export xlsx`` commands are untouched.
"""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from ..settings import Settings
from ..storage.db import Repository

HEADER = [
    "Kind", "Value", "Display_Name", "Company", "Role", "Requirements",
    "Source_Type", "Source_ID", "Source_URL", "Context",
    "First_Seen", "Last_Seen", "Times_Seen",
]


@dataclass
class ContactExportResult:
    path: Path
    rows: int
    since: str
    kinds: str
    dry_run: bool


def next_contact_path(directory: Path, today: date) -> Path:
    base = f"contacts_{today.isoformat()}"
    candidate = directory / f"{base}.csv"
    n = 1
    while candidate.exists():
        tag = chr(ord("A") + n) if n < 26 else str(n + 1)
        candidate = directory / f"{base}_{tag}.csv"
        n += 1
    return candidate


def _cell(value: Any) -> str:
    return " ".join(str(value or "").split())


def select_rows(
    repo: Repository,
    *,
    since: str = "",
    kinds: str = "",
    limit: int | None = None,
) -> list[tuple[Any, ...]]:
    wanted = {k.strip().lower() for k in kinds.split(",") if k.strip()}
    rows: list[tuple[Any, ...]] = []
    for c in repo.all_contacts_export_rows():
        kind = str(c["kind"] or "").lower()
        if wanted and kind not in wanted:
            continue
        stamp = str(c["last_seen"] or c["first_seen"] or "")
        if since and (not stamp or stamp < since):
            continue
        rows.append((
            kind, _cell(c["value"]), _cell(c["display_name"]), _cell(c["company"]),
            _cell(c["role"]), _cell(c["requirements"]), _cell(c["source_type"]),
            _cell(c["source_id"]), _cell(c["source_url"]), _cell(c["context"])[:300],
            _cell(c["first_seen"]), _cell(c["last_seen"]), c["times_seen"],
        ))
        if limit and len(rows) >= limit:
            break
    return rows


def export_contacts_csv(
    repo: Repository,
    settings: Settings,
    *,
    since: str = "",
    kinds: str = "",
    limit: int | None = None,
    dry_run: bool = False,
    directory: str | Path | None = None,
    today: date | None = None,
) -> ContactExportResult:
    out_dir = Path(directory) if directory else settings.path(str(settings.paths.data_dir)) / "exports"
    today = today or date.today()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = next_contact_path(out_dir, today)
    rows = select_rows(repo, since=since, kinds=kinds, limit=limit)
    if dry_run:
        return ContactExportResult(path, len(rows), since, kinds, True)

    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADER)
        writer.writerows(rows)
    os.replace(tmp, path)
    return ContactExportResult(path, len(rows), since, kinds, False)
