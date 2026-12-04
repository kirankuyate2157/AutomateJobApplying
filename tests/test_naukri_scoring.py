"""Unit tests for the Naukri scorer and profile-refresh helpers.

Pure logic - no browser, no network. Run with:
    .venv/bin/python -m pytest tests/test_naukri_scoring.py -q
"""
import unittest
from datetime import datetime
from datetime import timedelta

from jobpilot.domain.models import Job
from jobpilot.naukri.refresh import next_headline
from jobpilot.naukri.refresh import should_refresh
from jobpilot.naukri.scoring import NaukriJobScorer
from jobpilot.settings import Settings
from jobpilot.storage.db import Repository

NOW = datetime(2026, 10, 17, 12, 0)


def settings(**kw):
    s = Settings.load("config/settings.yaml")
    # Component tests focus on one rule at a time; clear the new live filters.
    s.naukri.target_titles = []
    s.naukri.experience_max = 2
    s.naukri.salary_floor = 0
    if kw:
        for k, v in kw.items():
            setattr(s.naukri, k, v)
    return s


def job(**kw):
    base = {
        "job_id": "1",
        "title": "Python Developer",
        "company": "TechCorp",
        "location": "Bengaluru, India",
        "description": "Python, Django, React role. Freshers welcome. 0-2 years experience.",
        "url": "https://www.naukri.com/job-listings/1",
        "posted_at": NOW - timedelta(hours=10),
    }
    base.update(kw)
    return Job(**base)


class NaukriScoringTests(unittest.TestCase):
    def setUp(self):
        self.scorer = NaukriJobScorer(settings(), now=NOW)

    def test_good_job_scores_above_threshold(self):
        s = self.scorer.score(job())
        self.assertIsNone(s.reject_reason)
        self.assertGreaterEqual(s.total, self.scorer.cfg.min_score)
        self.assertIn("python", s.matched_skills)

    def test_score_out_of_100(self):
        s = self.scorer.score(job())
        self.assertLessEqual(s.total, 100)
        # breakdown keys present
        self.assertTrue(any("skills" in r for r in s.reasons))
        self.assertTrue(any("title" in r for r in s.reasons))
        self.assertTrue(any("freshness" in r for r in s.reasons))

    def test_hard_reject_title_blacklist(self):
        bad_titles = [
            "Sales Executive", "BPO Voice Process", "Customer Support Associate",
            "Manual Testing Engineer", "SAP Consultant", ".NET Developer",
            "Java-only Backend", "PHP-only Developer", "Unpaid Internship",
            "Sales Intern",
        ]
        for title in bad_titles:
            with self.subTest(title=title):
                j = job(title=title, description=f"{title} role hiring now.")
                s = self.scorer.score(j)
                self.assertIsNotNone(s.reject_reason, f"should reject: {title}")
                self.assertEqual(s.total, 0)

    def test_hard_reject_company_blacklist(self):
        s = settings(hard_reject_companies=["EvilCorp"])
        scorer = NaukriJobScorer(s, now=NOW)
        j = job(company="EvilCorp", description="Python Django role.")
        s2 = scorer.score(j)
        self.assertIsNotNone(s2.reject_reason)
        self.assertIn("blacklisted company", s2.reject_reason)

    def test_hard_reject_experience_above_one_year(self):
        j = job(description="Requires 3+ years of Python Django experience. 3-5 years.")
        s = self.scorer.score(j)
        self.assertIsNotNone(s.reject_reason)
        self.assertIn("years", s.reject_reason)

    def test_hard_reject_posted_older_than_seven_days(self):
        j = job(posted_at=NOW - timedelta(days=10))
        s = self.scorer.score(j)
        self.assertIsNotNone(s.reject_reason)
        self.assertIn("days ago", s.reject_reason)

    def test_freshness_last_48h_scores_highest(self):
        self.scorer = NaukriJobScorer(settings(freshness_days=7), now=NOW)
        recent = self.scorer.score(job(posted_at=NOW - timedelta(hours=10))).total   # 15 pts
        mid = self.scorer.score(job(posted_at=NOW - timedelta(hours=60))).total       # 8 pts (48-72h)
        stale = self.scorer.score(job(posted_at=NOW - timedelta(hours=100))).total    # 3 pts (72-168h)
        self.assertGreater(recent, mid)
        self.assertGreater(mid, stale)

    def test_fresher_wording_scores(self):
        fresher = self.scorer.score(job(title="Python Developer - Fresher",
                                        description="Freshers welcome. 0-2 years."))
        experienced = self.scorer.score(job(title="Senior Python Developer",
                                            description="5+ years experience required."))
        # fresher-friendly wording adds 10 pts; experience requirement hurts
        self.assertGreater(fresher.total, experienced.total)

    def test_remote_location_scores(self):
        remote = self.scorer.score(job(location="Remote", description="Python role, work from home."))
        onsite = self.scorer.score(job(location="Austin, Texas", description="Python role, onsite."))
        self.assertGreaterEqual(remote.total, onsite.total)

    def test_salary_above_floor_scores(self):
        s_high = settings(salary_floor=1000000)
        scorer_high = NaukriJobScorer(s_high, now=NOW)
        well_paid = scorer_high.score(job(description="Salary 18 LPA.")).total
        low_paid = scorer_high.score(job(description="Salary 3 LPA.")).total
        self.assertGreater(well_paid, low_paid)

    def test_target_title_filter(self):
        s = settings(target_titles=["software engineer", "full stack"])
        scorer = NaukriJobScorer(s, now=NOW)
        wanted = scorer.score(job(title="Full - Stack Developer"))
        other = scorer.score(job(title="Data Entry Operator"))
        self.assertIsNone(wanted.reject_reason)
        self.assertIsNotNone(other.reject_reason)
        self.assertIn("target roles", other.reject_reason)

    def test_salary_below_floor_hard_reject_and_lacs_pa_parsing(self):
        s = settings(salary_floor=1000000)
        scorer = NaukriJobScorer(s, now=NOW)
        low = scorer.score(job(description="Salary 7.5-9 Lacs PA. Python role."))
        good = scorer.score(job(description="Salary 17-30 Lacs PA. Python role."))
        self.assertIsNotNone(low.reject_reason)
        self.assertIn("salary", low.reject_reason)
        self.assertIsNone(good.reject_reason)

    def test_threshold_configurable(self):
        s = settings(min_score=90)
        scorer = NaukriJobScorer(s, now=NOW)
        good = scorer.score(job())
        # the config value is used as the apply threshold by the runner
        self.assertEqual(s.naukri.min_score, 90)
        self.assertGreater(good.total, 0)


class ProfileRefreshTests(unittest.TestCase):
    def test_next_headline_never_repeats_back_to_back(self):
        variants = ["Headline A", "Headline B", "Headline C"]
        last = None
        seen = []
        for _ in range(6):
            h = next_headline(variants, last)
            seen.append(h)
            if last is not None:
                self.assertNotEqual(h, last)
            last = h
        # all variants should appear over a rotation
        self.assertEqual(set(seen), set(variants))

    def test_next_headline_empty_variants(self):
        self.assertEqual(next_headline([], None), "")

    def test_should_refresh_no_previous(self):
        repo = Repository(":memory:")
        ok, reason = should_refresh(repo, 20)
        self.assertTrue(ok)
        self.assertIn("no previous refresh", reason)

    def test_should_refresh_skips_within_min_hours(self):
        repo = Repository(":memory:")
        repo.record_profile_update("Old Headline", "/resume.pdf", True)
        ok, reason = should_refresh(repo, 20)
        self.assertFalse(ok)
        self.assertIn("last refreshed", reason)

    def test_should_refresh_allows_after_min_hours(self):
        repo = Repository(":memory:")
        # simulate an old update (25h ago) -> allowed
        repo.conn.execute(
            "INSERT INTO naukri_profile_updates(updated_at, headline, resume_path, success) "
            "VALUES(?,?,?,1)",
            ((NOW - timedelta(hours=25)).isoformat(timespec="seconds"), "Old", "/resume.pdf"))
        repo.conn.commit()
        ok, _reason = should_refresh(repo, 20)
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
