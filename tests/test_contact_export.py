"""All-contact-kind CSV export tests."""

from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path

from jobpilot.reporting.contact_export import HEADER
from jobpilot.reporting.contact_export import export_contacts_csv
from jobpilot.reporting.contact_export import next_contact_path
from jobpilot.settings import MailExportSettings
from jobpilot.settings import Settings
from jobpilot.storage.db import Repository

TODAY = date(2026, 12, 4)


class ContactExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = Repository(self.root / "test.db")
        self.settings = Settings(mail_export=MailExportSettings(export_dir=str(self.root / "out")))
        self.repo.add_post("p1", "https://ln/1", "Sankari HR", "text", "1d", "q", 1, 8,
                           ["python"], "Acme", "Python")
        self.repo.add_contact("email", "hr@acme.com", "post", "p1",
                              display_name="Sankari", company="Acme", role="python",
                              requirements="Python")
        self.repo.add_contact("phone", "+911234567890", "post", "p1")
        self.repo.add_contact("link", "https://example.com/job/1", "post", "p1")

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def test_path_suffixes(self):
        out = self.root / "out"
        out.mkdir()
        first = next_contact_path(out, TODAY)
        self.assertEqual(first.name, "contacts_2026-12-04.csv")
        first.touch()
        self.assertEqual(next_contact_path(out, TODAY).name, "contacts_2026-12-04_B.csv")

    def test_exports_all_kinds_with_metadata(self):
        result = export_contacts_csv(self.repo, self.settings, directory=self.root / "out", today=TODAY)
        self.assertEqual(result.rows, 3)
        with open(result.path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(list(rows[0].keys()), HEADER)
        by_kind = {r["Kind"]: r for r in rows}
        self.assertEqual(by_kind["phone"]["Value"], "+911234567890")
        self.assertEqual(by_kind["email"]["Company"], "Acme")
        self.assertEqual(by_kind["email"]["Requirements"], "Python")
        self.assertEqual(by_kind["email"]["Source_URL"], "https://ln/1")

    def test_kind_and_since_filters(self):
        result = export_contacts_csv(self.repo, self.settings, directory=self.root / "out",
                                     kinds="phone,link", today=TODAY)
        self.assertEqual(result.rows, 2)
        future = export_contacts_csv(self.repo, self.settings, directory=self.root / "out",
                                     since="2099-01-01T00:00:00", today=TODAY)
        self.assertEqual(future.rows, 0)
        # space-separated stamps are normalised the same way as ISO ones
        future_space = export_contacts_csv(self.repo, self.settings, directory=self.root / "out",
                                           since="2099-01-01 00:00", today=TODAY)
        self.assertEqual(future_space.rows, 0)

    def test_fresh_only_excludes_reseen_older_contacts(self):
        # email was first seen on Dec 3 but scraped again today: it must NOT
        # appear in a fresh-only export, while the normal --since does include it.
        self.repo.conn.execute(
            "UPDATE contacts SET first_seen='2026-12-03T08:00:00', "
            "last_seen='2026-12-05T09:00:00' WHERE value='hr@acme.com'")
        self.repo.conn.execute(
            "UPDATE contacts SET first_seen='2026-12-05T10:00:00', "
            "last_seen='2026-12-05T10:00:00' WHERE value IN ('+911234567890', "
            "'https://example.com/job/1')")
        self.repo.conn.commit()

        normal = export_contacts_csv(self.repo, self.settings, directory=self.root / "out",
                                     since="2026-12-05T00:00:00", today=TODAY)
        self.assertEqual(normal.rows, 3)

        fresh = export_contacts_csv(self.repo, self.settings, directory=self.root / "out",
                                    since="2026-12-05T00:00:00", fresh_only=True, today=TODAY)
        self.assertEqual(fresh.rows, 2)
        with open(fresh.path, encoding="utf-8-sig", newline="") as fh:
            values = {r["Value"] for r in csv.DictReader(fh)}
        self.assertNotIn("hr@acme.com", values)
        self.assertIn("+911234567890", values)

    def test_new_file_each_run(self):
        first = export_contacts_csv(self.repo, self.settings, directory=self.root / "out", today=TODAY)
        second = export_contacts_csv(self.repo, self.settings, directory=self.root / "out", today=TODAY)
        self.assertNotEqual(first.path.name, second.path.name)
        self.assertEqual(second.path.name, "contacts_2026-12-04_B.csv")

    def test_dry_run(self):
        result = export_contacts_csv(self.repo, self.settings, directory=self.root / "out",
                                     dry_run=True, today=TODAY)
        self.assertEqual(result.rows, 3)
        self.assertFalse(result.path.exists())


if __name__ == "__main__":
    unittest.main()
