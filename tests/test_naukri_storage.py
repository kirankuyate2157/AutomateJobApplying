"""Naukri uses its own tables, never the shared LinkedIn jobs table."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jobpilot.domain.models import Job
from jobpilot.naukri import storage as nstore
from jobpilot.storage.db import Repository


class NaukriStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Repository(Path(self.tmp.name) / "test.db")
        nstore.ensure_table(self.repo)
        self.job = Job(job_id="N123", title="Python Developer", company="Acme",
                       url="https://www.naukri.com/job-listings-python-acme-N123")

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def test_table_is_separate_from_jobs(self):
        nstore.upsert(self.repo, self.job, "naukri:python")
        self.assertEqual(self.repo.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertEqual(self.repo.conn.execute("SELECT COUNT(*) FROM naukri_jobs").fetchone()[0], 1)

    def test_status_and_finality(self):
        nstore.upsert(self.repo, self.job, "naukri:python", 80.0)
        self.assertFalse(nstore.is_final(self.repo, "N123", False))
        nstore.set_status(self.repo, "N123", "skipped", "low score")
        self.assertTrue(nstore.is_final(self.repo, "N123", False))
        row = self.repo.conn.execute("SELECT * FROM naukri_jobs").fetchone()
        self.assertEqual(row["score"], 80.0)
        self.assertEqual(row["status"], "skipped")

    def test_applied_counter_counts_only_today(self):
        nstore.upsert(self.repo, self.job, "naukri:python")
        nstore.set_status(self.repo, "N123", "applied")
        self.assertEqual(nstore.count_applied_today(self.repo), 1)


if __name__ == "__main__":
    unittest.main()
