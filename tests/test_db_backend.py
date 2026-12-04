"""Optional PostgreSQL integration test.

Set JOBPILOT_TEST_PG_DSN=postgresql://user:pass@host:5432/db to run it.
Without that env var the test skips, so the default SQLite suite stays fast.
"""

from __future__ import annotations

import os
import unittest

from jobpilot.settings import DatabaseSettings
from jobpilot.settings import Settings
from jobpilot.storage.db import Repository
from jobpilot.storage.db_factory import open_repository

DSN = os.getenv("JOBPILOT_TEST_PG_DSN", "")


@unittest.skipUnless(DSN, "JOBPILOT_TEST_PG_DSN not set")
class PostgresBackendTests(unittest.TestCase):
    def setUp(self):
        from jobpilot.storage.db_adapters import PgConnection
        conn = PgConnection(DSN)
        # clean only jobpilot tables, never the whole schema
        conn.execute("DROP TABLE IF EXISTS contacts, posts, jobs, mail_queue, "
                     "mail_exported_contacts, mail_export_runs, questions, search_stats, "
                     "runs, outreach_contacts, outreach_messages, outreach_campaigns CASCADE")
        conn.execute("INSERT INTO jobpilot_schema_meta(id,version) VALUES(1,0) "
                     "ON CONFLICT(id) DO UPDATE SET version=0")
        conn.commit()
        self.repo = Repository(conn)

    def tearDown(self):
        self.repo.close()

    def test_repository_api_works_on_postgres(self):
        self.assertGreaterEqual(self.repo.conn.execute("PRAGMA user_version").fetchone()[0], 6)
        self.assertTrue(self.repo.add_post("p1", "u", "A", "text", "1d", "q", 1, 8,
                                           ["python"], "Acme", "Python"))
        self.assertTrue(self.repo.add_contact("email", "hr@acme.com", "post", "p1",
                                              display_name="S", company="Acme"))
        self.assertFalse(self.repo.add_contact("email", "hr@acme.com", "post", "p1"))
        self.assertTrue(self.repo.add_contact("phone", "+911234567890", "post", "p1"))
        row = self.repo.conn.execute("SELECT * FROM contacts WHERE value='hr@acme.com'").fetchone()
        self.assertEqual(row["company"], "Acme")
        self.assertEqual(row["times_seen"], 2)
        self.assertTrue(self.repo.queue_mail("a@b.com", "s", "t", "<p>t</p>", "", "post", "p1"))
        self.assertEqual(self.repo.approve_pending_mail(), 1)
        self.repo.mark_mail(1, "sent")
        self.assertEqual(self.repo.count_mail_sent_today(), 1)
        self.repo.record_search("k", 3, 1)
        self.repo.record_search("k", 2, 1)
        self.assertEqual(self.repo.search_stats()["k"], (5, 2, 2))
        run_id = self.repo.start_run(True)
        self.assertGreater(run_id, 0)
        self.repo.finish_run(run_id, 1, 0, 0, 0)
        export_id = self.repo.start_mail_export("f.csv", "/tmp/f.csv")
        self.assertGreater(export_id, 0)
        self.repo.record_mail_exported(export_id, ["hr@acme.com"])
        self.assertEqual(self.repo.exported_emails(), {"hr@acme.com"})
        self.repo.finish_mail_export(export_id, 1)
        self.assertEqual(len(self.repo.mail_export_candidates()), 1)
        self.assertEqual(len(self.repo.all_contacts_export_rows()), 2)
        self.assertEqual(len(self.repo.fetch_table("contacts")[1]), 2)

    def test_factory_selects_backend(self):
        sqlite_settings = Settings()
        self.assertIsInstance(open_repository(sqlite_settings), Repository)
        pg_settings = Settings(database=DatabaseSettings(backend="postgres", postgres_dsn=DSN))
        repo = open_repository(pg_settings)
        self.assertGreaterEqual(repo.conn.execute("PRAGMA user_version").fetchone()[0], 6)
        repo.close()


if __name__ == "__main__":
    unittest.main()
