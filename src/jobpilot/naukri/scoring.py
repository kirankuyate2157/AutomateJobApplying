"""Naukri job scoring: 0-100 fit score + hard rejects.

Weights (config-driven via settings.naukri):
    skill overlap (weighted to Python/FastAPI/Django/React/Next.js/Node.js): 40
    title match: 20
    freshness (last 48h highest): 15
    fresher-friendly wording: 10
    location or remote match: 10
    salary above floor: 5
Total: 100. Apply only at score >= settings.naukri.min_score (default 65).

Zero imports from LinkedIn code. Pure logic - no Selenium, no network. Easy to
unit-test with sample Job objects (see tests/test_naukri_scoring.py).
"""
from __future__ import annotations

import re
from datetime import datetime

from ..domain.models import Job
from ..domain.models import JobScore
from ..settings import Settings

# Skills that carry extra weight in the skill-overlap component.
_WEIGHTED_SKILLS = {
    "python", "fastapi", "django", "react", "next.js", "nextjs", "node.js", "nodejs",
}
# Title words that signal a fresher-friendly role.
_FRESHER_WORDS = {"fresher", "freshers", "entry", "entry-level", "0-2", "0 to 2",
                  "trainee", "graduate", "junior", "intern"}
# Remote / location-agnostic signals.
_REMOTE = re.compile(r"remote|anywhere|work from home|wfh|work from anywhere", re.I)
_TOKEN = re.compile(r"[a-z0-9+#.]+")

# Title blacklist (hard reject). Checked as case-insensitive substring words.
_TITLE_REJECT = [
    "sales", "bpo", "support", "manual testing", "sap",
    ".net", "dotnet", "java-only", "php-only", "unpaid", "intern",
]


def _tokens(text: str) -> set[str]:
    return set(_TOKEN.findall(text.lower()))


def _word_present(word: str, text: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(word.lower())}(?![\w])", text.lower()) is not None


def _title_contains_any(title: str, words: list[str]) -> bool:
    low = title.lower()
    return any(w in low for w in words)


class NaukriJobScorer:
    def __init__(self, settings: Settings, now: datetime | None = None):
        self.cfg = settings.naukri
        self._now = now or datetime.now()
        # Weighted skill canonical names (lowercased) -> bonus weight.
        self.weighted_skills = {s.lower() for s in _WEIGHTED_SKILLS}

    # ---------------------------------------------------------------- public
    def score(self, job: Job) -> JobScore:
        """Return a JobScore. reject_reason set => hard skip regardless of total."""
        reject = self._hard_reject(job)
        if reject:
            return JobScore(0, [reject], reject, [], [])

        text = f"{job.title} {job.description}".lower()
        job_tokens = _tokens(text)

        # --- skill overlap (40), weighted toward core stack ----------------
        required = sorted(s for s in job_tokens if s in self.weighted_skills or s in _SKILL_VOCAB)
        matched = sorted(s for s in required if s in self.weighted_skills)
        # Weighted score: each matched core skill worth more.
        weighted_matched = sum(2.0 if s in self.weighted_skills else 1.0 for s in matched)
        weighted_required = sum(2.0 if s in self.weighted_skills else 1.0 for s in required) or 1.0
        skill_pts = 40.0 * min(1.0, weighted_matched / weighted_required)

        # --- title match (20) ---------------------------------------------
        title_pts = self._title_points(job.title)

        # --- freshness (15), last 48h highest ------------------------------
        fresh_pts = self._freshness_points(job)

        # --- fresher-friendly wording (10) --------------------------------
        fresher_pts = 10.0 if _title_contains_any(job.title, _FRESHER_WORDS) \
            or any(w in text for w in _FRESHER_WORDS) else 0.0

        # --- location or remote match (10) --------------------------------
        loc_pts = self._location_points(job)

        # --- salary above floor (5) ---------------------------------------
        salary_pts = self._salary_points(job)

        total = skill_pts + title_pts + fresh_pts + fresher_pts + loc_pts + salary_pts
        reasons = [
            f"skills {len(matched)}/{len(required)} -> {skill_pts:.0f}/40",
            f"title {title_pts:.0f}/20",
            f"freshness {fresh_pts:.0f}/15",
            f"fresher {fresher_pts:.0f}/10",
            f"location {loc_pts:.0f}/10",
            f"salary {salary_pts:.0f}/5",
        ]
        return JobScore(round(total, 1), reasons, None, matched, required)

    # ---------------------------------------------------------------- hard rejects
    def _hard_reject(self, job: Job) -> str | None:
        text = f"{job.title} {job.description}".lower()

        # Company blacklist
        if job.company and job.company.lower() in {c.lower() for c in self.cfg.hard_reject_companies}:
            return f"blacklisted company: {job.company}"

        # Only the platforms/roles we actually target (software/full-stack/AI).
        if self.cfg.target_titles:
            title_norm = re.sub(r"[^a-z0-9]+", " ", job.title.lower())
            if not any(re.sub(r"[^a-z0-9]+", " ", t.lower()) in title_norm
                       for t in self.cfg.target_titles):
                return f"title not in target roles: {job.title}"

        # Stated salary below the floor is a hard reject (unknown is allowed).
        salary = self._extract_salary(job.description)
        if self.cfg.salary_floor > 0 and salary is not None and salary < self.cfg.salary_floor:
            return f"salary {salary / 100000:g} LPA below floor {self.cfg.salary_floor / 100000:g}"

        # Title blacklist
        for word in self.cfg.hard_reject_titles:
            if _word_present(word, text):
                return f"contains avoided keyword: {word}"

        # Experience above 1 year (hard limit for this module)
        exp_years = self._experience_years(job.description)
        if exp_years is not None and exp_years > self.cfg.experience_max:
            return f"requires {exp_years:g}+ years (limit {self.cfg.experience_max})"

        # Freshness window is config-driven (default: 2 days)
        if job.posted_at is not None:
            age_days = (self._now - job.posted_at).total_seconds() / 86400.0
            limit_days = max(2, self.cfg.freshness_days)
            if age_days > limit_days:
                return f"posted {age_days:.0f} days ago (> {limit_days} days)"

        return None

    # ---------------------------------------------------------------- components
    def _title_points(self, title: str) -> float:
        """20 points: overlap with the user's target roles from profile."""
        title_tokens = _tokens(re.sub(r"[^a-z0-9]+", " ", title.lower()))
        roles = self.cfg.target_titles or self.cfg.keywords
        best = 0.0
        for role in roles:
            role_tokens = _tokens(re.sub(r"[^a-z0-9]+", " ", role.lower()))
            if role_tokens:
                best = max(best, len(role_tokens & title_tokens) / len(role_tokens))
        return 20.0 * best

    def _freshness_points(self, job: Job) -> float:
        """15 points max. Last 48 hours score highest."""
        if job.posted_at is None:
            return 6.0
        age_h = (self._now - job.posted_at).total_seconds() / 3600.0
        if age_h <= 24:
            return 15.0
        if age_h <= 48:
            return 12.0
        if age_h <= 72:
            return 8.0
        if age_h <= 168:
            return 3.0
        return 0.0

    def _location_points(self, job: Job) -> float:
        """10 points if remote or matches an authorized/configured location."""
        loc = (job.location or "").lower()
        if _REMOTE.search(loc):
            return 10.0
        for loc_name in self.cfg.locations:
            if loc_name.lower() in loc:
                return 10.0
        return 0.0

    def _salary_points(self, job: Job) -> float:
        """5 points if salary above floor (best effort from description)."""
        if self.cfg.salary_floor <= 0:
            return 5.0
        salary = self._extract_salary(job.description)
        if salary is None:
            return 2.0   # unknown: neutral-ish
        return 5.0 if salary >= self.cfg.salary_floor else 0.0

    def _experience_years(self, description: str) -> float | None:
        """Extract minimum years of experience from text, e.g. '0-1 years', '1 year'."""
        text = description.lower()
        patterns = [
            r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*years?",
            r"(\d+(?:\.\d+)?)\s*\+\s*years?",
            r"(\d+(?:\.\d+)?)\s*years?",
            r"(\d+(?:\.\d+)?)\s*yrs?",
        ]
        for pat in patterns:
            m = re.search(pat, text)
            if m:
                return float(m.group(1))
        return None

    def _extract_salary(self, description: str) -> float | None:
        """Best-effort salary extraction (INR per annum). Returns None if unknown."""
        text = description.lower()
        # Naukri cards write "17-30 Lacs PA" / "Not Disclosed".
        m = re.search(r"([\d.]+)\s*-\s*([\d.]+)\s*(?:lacs?\s*pa|lpa|lakhs?)", text)
        if m:
            return float(m.group(2)) * 100000.0          # upper end of the band
        m = re.search(r"([\d.]+)\s*(?:lacs?\s*pa|lpa|lakh|lakhs)", text)
        if m:
            return float(m.group(1)) * 100000.0
        m = re.search(r"([\d,]+)\s*-\s*([\d,]+)\s*per\s*annum", text)
        if m:
            return float(m.group(2).replace(",", ""))
        return None


# Canonical skill vocabulary (lowercased) used to detect skills in job text.
# Keeps scoring self-contained without importing LinkedIn extraction.
_SKILL_VOCAB = {
    "python", "java", "javascript", "typescript", "c++", "c", "sql", "nosql",
    "django", "flask", "fastapi", "node.js", "nodejs", "react", "reactjs",
    "next.js", "nextjs", "angular", "vue", "html", "css", "tailwind",
    "postgresql", "mysql", "mongodb", "redis", "aws", "azure", "gcp",
    "docker", "kubernetes", "git", "rest", "rest api", "graphql",
}
