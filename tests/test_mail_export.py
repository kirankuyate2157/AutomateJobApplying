"""Tests for the unique mail-ready CSV export flow."""

from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path

from jobpilot.reporting.mail_export import export_mail_csv
from jobpilot.reporting.mail_export import header
from jobpilot.reporting.mail_export import next_export_path
from jobpilot.reporting.mail_export import normalize_since
from jobpilot.reporting.mail_export import select_rows
from jobpilot.settings import MailExportSettings
from jobpilot.settings import Settings
from jobpilot.storage.db import Repository

TODAY = date(2026, 12, 4)


class MailExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = Repository(self.root / "test.db")
        self.settings = Settings(mail_export=MailExportSettings(export_dir=str(self.root / "out")))
        self.repo.add_post("p1", "url", "Sankari HR", "We are hiring", "1d", "hiring python", 1,
                           8, ["python"], "Digipulse", "Python, Django")
        self.repo.add_contact("email", "sankari@digipulsetech.com", "post", "p1")
        self.repo.add_contact("email", "dup@digipulsetech.com", "post", "p1")
        self.repo.add_contact("email", "dup@digipulsetech.com", "post", "p1")  # UNIQUE ignored
        self.repo.add_contact("email", "me@example.com", "post", "p1")          # self, skipped
        self.repo.queue_mail("sankari@digipulsetech.com", "subj", "text", "<p>text</p>", "", "post", "p1")
        mail_id = self.repo.mail_batch(["pending"], 10)[0]["id"]
        self.repo.mark_mail(mail_id, "sent")

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def test_path_suffixes_never_overwrite(self):
        out = self.root / "out"
        out.mkdir()
        first = next_export_path(out, TODAY)
        self.assertEqual(first.name, "dec_04_2026.csv")
        first.touch()
        second = next_export_path(out, TODAY)
        self.assertEqual(second.name, "dec_04_2026_B.csv")
        second.touch()
        self.assertEqual(next_export_path(out, TODAY).name, "dec_04_2026_C.csv")

    def test_header_matches_mailer_columns(self):
        self.assertEqual(header(TODAY), [
            "Email", "Name", "Pronounce", "Requirement", "Company", "Index",
            "Last_Status", "Notes", "CC", "Date_2026-12-04", "Last_Sent_At", "Sent_Via",
        ])

    def test_normalize_since(self):
        self.assertEqual(normalize_since("2026-12-04 09:00"), "2026-12-04T09:00:00")
        self.assertEqual(normalize_since("2026-12-04"), "2026-12-04T00:00:00")

    def test_export_is_unique_and_creates_new_file_each_run(self):
        first = export_mail_csv(self.repo, self.settings, "me@example.com", today=TODAY)
        second = export_mail_csv(self.repo, self.settings, "me@example.com", today=TODAY)
        self.assertEqual(first.rows, 2)
        self.assertEqual(second.rows, 0)
        self.assertEqual(first.path.name, "dec_04_2026.csv")
        self.assertEqual(second.path.name, "dec_04_2026_B.csv")
        with open(first.path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["Email"], "sankari@digipulsetech.com")
        self.assertEqual(rows[0]["Index"], "1")
        self.assertEqual(rows[0]["Company"], "Digipulse")
        self.assertEqual(rows[0]["Name"], "Sankari")
        self.assertEqual(rows[0]["Sent_Via"], "smtp")
        self.assertTrue(rows[0]["Date_2026-12-04"].startswith("SENT "))
        self.assertNotIn("me@example.com", [r["Email"] for r in rows])

    def test_db_remembers_exported_contacts(self):
        export_mail_csv(self.repo, self.settings, "me@example.com", today=TODAY)
        self.assertEqual(len(self.repo.exported_emails()), 2)
        runs = self.repo.conn.execute("SELECT * FROM mail_export_runs").fetchall()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["rows"], 2)

    def test_since_filters_by_timestamp(self):
        cols, rows = select_rows(
            self.repo, self.settings.mail_export, "me@example.com",
            since="2099-01-01T00:00:00", today=TODAY)
        self.assertEqual(len(cols), 12)
        self.assertEqual(rows, [])

    def test_only_sent(self):
        _cols, rows = select_rows(
            self.repo, self.settings.mail_export, "me@example.com",
            only_sent=True, today=TODAY)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "sankari@digipulsetech.com")
        self.assertEqual(rows[0][6], "SENT")

    def test_include_exported_reexports(self):
        export_mail_csv(self.repo, self.settings, "me@example.com", today=TODAY)
        result = export_mail_csv(self.repo, self.settings, "me@example.com",
                                 include_exported=True, today=TODAY)
        self.assertEqual(result.rows, 2)

    def test_existing_mailer_csv_prevents_duplicate_send(self):
        out = self.root / "out"
        out.mkdir()
        (out / "dec_03_2026.csv").write_text(
            "Email,Name,Index\nsankari@digipulsetech.com,Sankari,1\n", encoding="utf-8-sig")
        result = export_mail_csv(self.repo, self.settings, "me@example.com", today=TODAY)
        self.assertEqual(result.rows, 1)
        with open(result.path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual([r["Email"] for r in rows], ["dup@digipulsetech.com"])

    def test_dry_run_writes_nothing(self):
        result = export_mail_csv(self.repo, self.settings, "me@example.com", dry_run=True, today=TODAY)
        self.assertEqual(result.rows, 2)
        self.assertFalse(result.path.exists())
        self.assertEqual(len(self.repo.exported_emails()), 0)


if __name__ == "__main__":
    unittest.main()
