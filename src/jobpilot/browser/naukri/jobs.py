"""Naukri job-search scraping: SearchSpec in, Job objects out.

Implements the `JobSource` protocol (see features/jobs/ports.py) so the Naukri
runner inherits dedupe, scoring, throttle, quota and recording for free.

NOTE: selectors live in browser/naukri/selectors.py. These are best-effort
starting points and MUST be tuned against the live Naukri DOM (Chrome DevTools)
before the first real search run. Move correct selectors to the FRONT of the
lists in selectors.py.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Iterator

from ...core.context import AppContext
from ...domain.models import Job
from ...extraction.timeparse import parse_relative_time
from ...search.strategy import SearchSpec
from ..helpers import find_all
from ..helpers import find_first
from ..helpers import pause
from ..helpers import text_of
from . import selectors as S
from .session import guard

log = logging.getLogger(__name__)


class NaukriJobSource:
    def __init__(self, ctx: AppContext):
        self.ctx = ctx
        self.driver = ctx.driver

    def iter_jobs(self, spec: SearchSpec) -> Iterator[Job]:
        d, cfg = self.driver, self.ctx.settings
        naukri_cfg = cfg.naukri
        seen: set[str] = set()
        for page in range(naukri_cfg.max_pages_per_query):
            url = self._build_search_url(spec, page)
            d.get(url)
            pause(2, 3)
            guard(d, naukri_cfg.verification_timeout_s)
            if find_first(d, S.JOB_CARDS, timeout=8) is None:
                log.info("no results on page %d for %r", page + 1, spec.key)
                return
            count = len(find_all(d, S.JOB_CARDS))
            for index in range(count):
                cards = find_all(d, S.JOB_CARDS)
                if index >= len(cards):
                    break
                try:
                    job = self._open_card(cards[index], spec)
                except Exception:
                    log.debug("card %d unreadable, skipping", index, exc_info=True)
                    continue
                if job is not None and job.job_id not in seen:
                    seen.add(job.job_id)
                    yield job

    # ---------------------------------------------------------------- internals
    def _build_search_url(self, spec: SearchSpec, page: int) -> str:
        """Build a Naukri search URL (verified shape: /<keyword>-jobs?k=...)."""
        from urllib.parse import quote

        cfg = self.ctx.settings.naukri
        keyword = (spec.keywords or "python developer").strip()
        slug = quote(keyword.replace(" ", "-"))
        url = (f"{S.SEARCH_BASE_URL}{slug}-jobs?k={quote(keyword)}"
               f"&jobAge={cfg.freshness_days}")
        location = (spec.location or "").split(",")[0].strip()
        if location:
            url += f"&l={quote(location)}"
        if page:
            url += f"&page={page + 1}"
        return url

    def _open_card(self, card, spec: SearchSpec) -> Job | None:
        link = find_first(card, S.JOB_CARD_LINK)
        href = link.get_attribute("href") if link is not None else ""
        href = S.job_link(href)
        # The card itself carries the stable Naukri job id (verified Dec 2026).
        job_id = (card.get_attribute("data-job-id") or "").strip() if hasattr(card, "get_attribute") else ""
        if not job_id:
            job_id = self._extract_job_id(href)
        if not job_id:
            return None

        # Optional fields are often absent (e.g. salary "Not Disclosed").
        # text_of(None) raises, so never call it on a missing element.
        def field(selectors) -> str:
            el = find_first(card, selectors)
            return text_of(el) if el is not None else ""

        title = field(S.JOB_CARD_TITLE)
        company = field(S.JOB_CARD_COMPANY)
        location = field(S.JOB_CARD_LOCATION)
        experience = field(S.JOB_CARD_EXPERIENCE)
        salary = field(S.JOB_CARD_SALARY)
        posted_text = field(S.JOB_CARD_POSTED)
        skills = [text_of(el) for el in find_all(card, S.JOB_CARD_SKILLS) if el is not None]

        posted_at = self._parse_posted(posted_text)

        card_text = text_of(card)
        description = (f"{card_text}\n{title} at {company}. {location}. {experience}. "
                       f"{salary}. Skills: {', '.join(skills)}")

        return Job(
            job_id=job_id,
            title=title,
            company=company,
            location=location,
            url=href,
            posted_at=posted_at,
            description=description,
            query=spec.key,
        )

    def _extract_job_id(self, href: str) -> str:
        if not href:
            return ""
        m = re.search(r"/job-listings/([^/?#]+)", href)
        if m:
            return m.group(1)
        m = re.search(r"/jobs/([^/?#]+)", href)
        if m:
            return m.group(1)
        m = re.search(r"jobId[=:]([^&]+)", href)
        if m:
            return m.group(1)
        # Naukri slugs end in the numeric job id: ...-021226502840
        m = re.search(r"-(\d{8,})(?:[/?#]|$)", href)
        if m:
            return m.group(1)
        return ""

    def _parse_posted(self, posted_text: str) -> datetime | None:
        if not posted_text:
            return None
        try:
            return parse_relative_time(posted_text)
        except Exception:
            return None


class NaukriJobSourcePort:
    """Alias kept for clarity: NaukriJobSource IS the JobSource protocol impl."""
    pass
