"""v6 contact metadata migration: additive, backfilled, no lost duplicates."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from jobpilot.storage.db import Repository


class ContactMetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "test.db"
        self.repo = Repository(self.path)

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def test_schema_upgraded_with_columns_and_indexes(self):
        self.assertGreaterEqual(self.repo.conn.execute("PRAGMA user_version").fetchone()[0], 6)
        cols = {r[1] for r in self.repo.conn.execute("PRAGMA table_info(contacts)")}
        self.assertTrue({"value_key", "display_name", "company", "role",
                         "requirements", "last_seen", "times_seen"} <= cols)
        indexes = {r[1] for r in self.repo.conn.execute("PRAGMA index_list(contacts)")}
        self.assertIn("idx_contacts_kind", indexes)
        self.assertIn("idx_contacts_first_seen", indexes)
        self.assertIn("uq_contacts_kind_value_key", indexes)

    def test_new_contact_stores_metadata(self):
        created = self.repo.add_contact(
            "email", "HR@Example.COM", "post", "p1", "context",
            display_name="Sankari HR", company="Example Corp",
            role="python", requirements="3+ years",
        )
        self.assertTrue(created)
        row = self.repo.conn.execute("SELECT * FROM contacts").fetchone()
        self.assertEqual(row["value_key"], "hr@example.com")
        self.assertEqual(row["company"], "Example Corp")
        self.assertEqual(row["requirements"], "3+ years")
        self.assertEqual(row["times_seen"], 1)
        self.assertTrue(row["last_seen"])

    def test_repeat_refreshes_freshness_without_duplicating(self):
        self.repo.add_contact("email", "hr@example.com", "post", "p1", "first")
        again = self.repo.add_contact(
            "email", "hr@example.com", "post", "p2", "second",
            company="Example Corp",
        )
        self.assertFalse(again)
        rows = self.repo.conn.execute("SELECT * FROM contacts").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["times_seen"], 2)
        self.assertEqual(rows[0]["company"], "Example Corp")

    def test_case_variant_is_not_a_second_contact(self):
        self.repo.add_contact("email", "hr@example.com", "post", "p1")
        self.repo.add_contact("email", "HR@example.com", "post", "p2")
        self.assertEqual(self.repo.conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0], 1)

    def test_backfill_from_existing_post(self):
        path = Path(self.tmp.name) / "old.db"
        old = sqlite3.connect(path)
        old.executescript(
            """
            CREATE TABLE contacts(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
                value TEXT NOT NULL, source_type TEXT, source_id TEXT, context TEXT,
                first_seen TEXT, UNIQUE(kind,value));
            CREATE TABLE posts(post_id TEXT PRIMARY KEY, url TEXT, author TEXT, text TEXT,
                posted_text TEXT, query TEXT, is_hiring INTEGER, hiring_score INTEGER,
                roles TEXT, first_seen TEXT, company TEXT, requirements TEXT);
            CREATE TABLE jobs(job_id TEXT PRIMARY KEY, title TEXT, company TEXT, hr_name TEXT);
            INSERT INTO posts VALUES('p1','u','Praveena K','text','1d','q',1,8,'python','2026-01-01','OldCo','Django');
            INSERT INTO contacts(kind,value,source_type,source_id,first_seen)
                VALUES('email','old@example.com','post','p1','2026-01-01');
            PRAGMA user_version = 5;
            """
        )
        old.close()
        upgraded = Repository(path)
        try:
            row = upgraded.conn.execute("SELECT * FROM contacts").fetchone()
            self.assertEqual(row["company"], "OldCo")
            self.assertEqual(row["display_name"], "Praveena K")
            self.assertEqual(row["requirements"], "Django")
            self.assertEqual(row["value_key"], "old@example.com")
            self.assertEqual(row["last_seen"], "2026-01-01")
        finally:
            upgraded.close()

    def test_export_prefers_contact_metadata(self):
        self.repo.add_contact("email", "x@example.com", "post", "p1",
                              display_name="Recruiter", company="ContactCo")
        row = self.repo.mail_export_candidates()[0]
        self.assertEqual(row["company"], "ContactCo")
        self.assertEqual(row["author"], "Recruiter")


if __name__ == "__main__":
    unittest.main()
