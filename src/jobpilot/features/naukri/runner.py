"""Naukri daily-run orchestration.

Flow per keyword: search -> dedupe (job_id) -> score -> hard-filter -> apply
-> record -> pause, until the daily cap is reached.

Reuses the shared Repository (jobs table + runs table) and NaukriJobScorer.
Browser work is done by NaukriJobSource + NaukriApplier, injected here so the
runner itself stays browser-free and testable.
"""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Callable
from typing import Iterator

from ...browser.naukri.apply import NaukriApplier
from ...browser.naukri.jobs import NaukriJobSource
from ...core.context import AppContext
from ...domain.models import Job
from ...exceptions import ManualInterventionRequired
from ...naukri import storage as nstore
from ...naukri.scoring import NaukriJobScorer
from ...settings import Settings
from ...storage.db import Repository

log = logging.getLogger(__name__)


@dataclass
class RunSummary:
    seen: int = 0
    applied: int = 0
    dry_run_ok: int = 0
    skipped: int = 0
    external: int = 0
    needs_review: int = 0
    failed: int = 0
    stopped: str = ""

    @property
    def done(self) -> int:
        return self.applied + self.dry_run_ok


class NaukriRunner:
    def __init__(self, ctx: AppContext, source: NaukriJobSource, applier: NaukriApplier,
                 sleep: Callable[[float], None] = time.sleep,
                 rng: random.Random | None = None):
        self.ctx = ctx
        self.repo: Repository = ctx.repo
        self.settings: Settings = ctx.settings
        self.dry_run = ctx.dry_run
        self.source = source
        self.applier = applier
        self.scorer = NaukriJobScorer(self.settings)
        self.sleep = sleep
        self.rng = rng or random.Random()
        self.cfg = self.settings.naukri
        self.max_new: int | None = None   # --limit: cap NEW applies, not the daily cap
        nstore.ensure_table(self.repo)

    def run(self, keywords: Iterator[str] | None = None) -> RunSummary:
        cfg = self.cfg
        summary = RunSummary()
        remaining = cfg.daily_cap - nstore.count_applied_today(self.repo)
        if self.max_new:
            remaining = min(remaining, self.max_new)
        if remaining <= 0:
            summary.stopped = f"daily cap {cfg.daily_cap} already met today"
            return summary

        run_id = self.repo.start_run(self.dry_run)
        try:
            keys = list(keywords) if keywords is not None else list(cfg.keywords)
            for key in keys:
                if summary.done >= remaining:
                    break
                self._run_keyword(key, summary, remaining)
        except ManualInterventionRequired as exc:
            summary.stopped = f"needs human: {exc}"
        finally:
            self.repo.finish_run(run_id, summary.done, summary.skipped, summary.failed,
                                 summary.needs_review, summary.stopped)
        return summary

    def _run_keyword(self, key: str, summary: RunSummary, remaining: int) -> None:
        from ...search.strategy import SearchSpec

        spec = SearchSpec(keywords=key, location=", ".join(self.cfg.locations),
                          freshness_seconds=self.cfg.freshness_days * 86400)
        seen = done = 0
        log.info("searching naukri keyword %r", key)
        try:
            for job in self.source.iter_jobs(spec):
                seen += 1
                summary.seen += 1
                status = self._handle(job, spec)
                if status == "applied":
                    done += 1
                    summary.applied += 1
                elif status == "dry_run_ok":
                    done += 1
                    summary.dry_run_ok += 1
                elif status == "skipped":
                    summary.skipped += 1
                elif status == "needs_review":
                    summary.needs_review += 1
                elif status == "external":
                    summary.external += 1
                elif status == "failed":
                    summary.failed += 1
                if status == "daily_limit":
                    summary.stopped = "Naukri daily application limit reached"
                    break
                # "known" (already finalized) is not counted
                if summary.done >= remaining:
                    log.info("daily cap filled")
                    break
        finally:
            pass

    def _handle(self, job: Job, spec) -> str:
        repo, cfg = self.repo, self.cfg

        # Idempotent: never re-process a finalized job (Naukri's own table)
        if nstore.is_final(repo, job.job_id, self.dry_run):
            return "known"

        # Per-card triage before scoring or opening anything else.
        profile = getattr(self.ctx, "profile", None)
        avoid = [str(k).lower() for k in getattr(profile, "avoid_keywords", [])]
        avoid_co = [str(k).lower() for k in getattr(profile, "avoid_companies", [])]
        if any(k in job.title.lower() for k in avoid) or job.company.lower() in avoid_co:
            nstore.set_status(repo, job.job_id, "skipped", "avoid list")
            return "skipped"
        if cfg.max_per_company and nstore.count_company_today(repo, job.company) >= cfg.max_per_company:
            nstore.set_status(repo, job.job_id, "skipped", "company cap reached today")
            return "skipped"
        if nstore.similar_exists(repo, job.title, job.company, job.location):
            nstore.set_status(repo, job.job_id, "skipped", "duplicate listing")
            return "skipped"

        score = self.scorer.score(job)
        nstore.upsert(repo, job, spec.key, score=score.total)

        if score.reject_reason or score.total < cfg.min_score:
            reason = score.reject_reason or f"score {score.total:.0f} < {cfg.min_score}"
            nstore.set_status(repo, job.job_id, "skipped", reason)
            log.info("skip  %-40.40s | %s", f"{job.title} @ {job.company}", reason)
            return "skipped"

        resume_path = str(self.ctx.settings.path(cfg.resume_path)) if cfg.resume_path else ""
        self.sleep(self.rng.uniform(cfg.delay_min_s, cfg.delay_max_s))
        result = self.applier.apply(job, resume_path)
        nstore.set_status(repo, job.job_id, result.status,
                          result.reason or (result.resume or resume_path),
                          result.external_url)
        if result.status == "external" and job.description:
            # Same contact-harvesting path the LinkedIn jobs use.
            from ...extraction.harvest import harvest_text
            try:
                harvest_text(repo, job.description, "naukri_job", job.job_id)
            except Exception:
                log.debug("contact harvest failed for %s", job.job_id, exc_info=True)

        log.info("%-12s %-40.40s | score %.0f | %s", result.status,
                 f"{job.title} @ {job.company}", score.total, result.reason)

        if result.status in ("applied", "dry_run_ok", "failed"):
            self.sleep(self.rng.uniform(cfg.delay_min_s, cfg.delay_max_s))
        return result.status
