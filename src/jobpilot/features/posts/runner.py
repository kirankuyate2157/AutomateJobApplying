"""Hiring-post pipeline: scrape -> classify -> extract contacts -> store.

Pure logic over a `PostSource` (anything with iter_posts(keyword)), so it is
testable without a browser.

AI extraction: when `ai_extractor` is given (built from a configured LLM in the
stage), company/requirements/emails are refined with the LLM; regex results are
used whenever AI is unavailable. Everything stays in the SQLite repo (memory).

Resumable: tracks last run time per keyword. Skips keywords scanned within
`min_hours_between_runs` (default 2h). If a keyword crashes mid-scroll (browser
session death), remaining keywords still get processed on the next run.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from typing import Iterator
from typing import Optional
from typing import Protocol

from ...domain.models import Post
from ...extraction.contacts import AIPostExtractor
from ...extraction.contacts import analyze_post
from ...settings import PostSettings
from ...storage.db import Repository

log = logging.getLogger(__name__)

# Minimum hours between re-scraping the same keyword to avoid hammering LinkedIn.
MIN_HOURS_BETWEEN_RUNS = 2


class PostSource(Protocol):
    def iter_posts(self, keyword: str) -> Iterator[Post]: ...


@dataclass
class PostSummary:
    scanned: int = 0
    hiring: int = 0
    new_contacts: int = 0
    duplicates: int = 0
    skipped_keywords: int = 0  # keywords skipped due to recent run


def _keyword_last_run(repo: Repository, keyword: str) -> Optional[datetime]:
    """Return the last run timestamp for a keyword, or None if never run."""
    row = repo.conn.execute(
        "SELECT last_run FROM search_stats WHERE key=?",
        (keyword,),
    ).fetchone()
    if row is None:
        return None
    try:
        return datetime.fromisoformat(row[0])
    except (ValueError, TypeError):
        return None


def _keyword_needs_run(repo: Repository, keyword: str, min_hours: int) -> bool:
    """Return True if `keyword` should be scanned now."""
    last = _keyword_last_run(repo, keyword)
    if last is None:
        return True
    elapsed = datetime.now() - last
    return elapsed >= timedelta(hours=min_hours)


def _record_keyword_run(repo: Repository, keyword: str) -> None:
    """Record that we ran this keyword now."""
    now = datetime.now().isoformat()
    repo.conn.execute(
        """INSERT INTO search_stats(key, seen, applied, runs, last_run)
           VALUES(?, 0, 0, 1, ?)
           ON CONFLICT(key) DO UPDATE SET
             runs = runs + 1,
             last_run = excluded.last_run""",
        (keyword, now),
    )
    repo.conn.commit()


def run_posts(
    repo: Repository,
    source: PostSource,
    cfg: PostSettings,
    ai_extractor: Optional[AIPostExtractor] = None,
) -> PostSummary:
    out = PostSummary()
    for keyword in cfg.keywords:
        # Skip keywords run within the minimum hours window (avoid hammering
        # LinkedIn and avoid re-scraping the same posts repeatedly).
        if not _keyword_needs_run(repo, keyword, MIN_HOURS_BETWEEN_RUNS):
            last = _keyword_last_run(repo, keyword)
            log.info(
                "skipping %r (last scanned %s, within %dh window)",
                keyword,
                last,
                MIN_HOURS_BETWEEN_RUNS,
            )
            out.skipped_keywords += 1
            continue

        log.info("scanning posts for %r", keyword)
        try:
            for post in source.iter_posts(keyword):
                if repo.post_known(post.post_id):
                    out.duplicates += 1
                    continue
                out.scanned += 1
                a = analyze_post(
                    post.text, post.hrefs, cfg.min_hiring_score,
                    ai_extractor=ai_extractor,
                )
                repo.add_post(
                    post.post_id,
                    post.url,
                    post.author,
                    post.text,
                    post.posted_text,
                    keyword,
                    a.is_hiring,
                    a.hiring_score,
                    a.roles,
                    company=a.company,
                    requirements=a.requirements,
                )
                if not a.is_hiring:
                    continue
                out.hiring += 1
                for c in a.contacts(post.text):
                    out.new_contacts += repo.add_contact(
                        c.kind, c.value, "post", post.post_id, c.context
                    )
        except Exception as exc:  # one bad keyword (browser crash) must not kill the run
            log.warning("keyword %r failed: %s — moving to next keyword", keyword, exc)
        finally:
            # Record that we attempted this keyword so we don't retry too soon.
            _record_keyword_run(repo, keyword)

    return out
