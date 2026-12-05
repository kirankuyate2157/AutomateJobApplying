"""Naukri CLI commands and pipeline stage.

Exposes `jobpilot naukri-login`, `jobpilot naukri-profile-refresh`,
`jobpilot naukri-search`, `jobpilot naukri-apply`, `jobpilot naukri-run-daily`,
`jobpilot naukri-report` — the same registration pattern as the LinkedIn
`apply` command (see features/jobs/stage.py). `cli.py` is never edited.

Zero imports from LinkedIn code.
"""
from __future__ import annotations

import argparse
import logging

from ...core.command import Command
from ...core.context import AppContext
from ...core.registry import commands
from ...core.registry import stages
from ...core.stage import StageResult

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ commands
def _configure_dry_live(p: argparse.ArgumentParser) -> None:
    p.add_argument("--live", action="store_true", help="really submit (overrides dry_run)")
    p.add_argument("--dry-run", action="store_true", help="force dry run (overrides settings)")
    p.add_argument("--limit", type=int, default=None, help="max jobs this run")


def _apply_overrides(args: argparse.Namespace, ctx: AppContext) -> None:
    if args.live:
        ctx.settings.apply.dry_run = False
        ctx.dry_run = False
    if args.dry_run:
        ctx.settings.apply.dry_run = True
        ctx.dry_run = True
    ctx.settings.naukri.dry_run = ctx.dry_run


def result_summary(s) -> str:
    lines = [
        "\n" + "=" * 60,
        "  NAUKRI RESULTS",
        "=" * 60,
        f"  Applied : {s.applied}",
        f"  Dry Run : {s.dry_run_ok}",
        f"  Skipped : {s.skipped}",
        f"  Needs Review : {s.needs_review}",
        f"  External : {s.external}",
        f"  Failed : {s.failed}",
        f"  Total Seen : {s.seen}",
        "=" * 60 + "\n",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------- naukri-login
def _run_login(ctx: AppContext, args: argparse.Namespace) -> int:
    from ...browser.naukri.session import ensure_logged_in
    ensure_logged_in(ctx.driver)
    print("Naukri login OK (session persisted in Chrome profile)")
    return 0


commands.register("naukri-login")(Command(
    "naukri-login", "Log in to Naukri (persistent profile; pauses for OTP/captcha)",
    _run_login, needs_context=True))


# ----------------------------------------------------------- naukri-profile-refresh
def _run_profile_refresh(ctx: AppContext, args: argparse.Namespace) -> int:
    from ...naukri.refresh import refresh_profile
    _apply_overrides(args, ctx)
    result = refresh_profile(ctx, dry_run=ctx.dry_run)
    print("Naukri profile-refresh:")
    print(f"  refreshed : {result['refreshed']}")
    print(f"  headline  : {result['headline']}")
    print(f"  resume    : {result['resume_path']}")
    print(f"  reason    : {result['reason']}")
    if result["screenshot"]:
        print(f"  screenshot: {result['screenshot']}")
    return 0


commands.register("naukri-profile-refresh")(Command(
    "naukri-profile-refresh",
    "Re-upload resume + rotate headline (skips if refreshed < refresh_min_hours ago)",
    _run_profile_refresh, needs_context=True))


# ---------------------------------------------------------------- naukri-search
def _run_search(ctx: AppContext, args: argparse.Namespace) -> int:
    from ...browser.naukri.jobs import NaukriJobSource
    from ...search.strategy import SearchSpec

    cfg = ctx.settings.naukri
    _apply_overrides(args, ctx)
    source = NaukriJobSource(ctx)
    limit = args.limit or 20

    count = 0
    for key in cfg.keywords:
        if count >= limit:
            break
        spec = SearchSpec(keywords=key, location=", ".join(cfg.locations),
                          freshness_seconds=cfg.freshness_days * 86400)
        for job in source.iter_jobs(spec):
            count += 1
            print(f"  [{count}] {job.title} @ {job.company} | {job.location} | {job.url}")
            if count >= limit:
                break
    print(f"\n{count} jobs surfaced (dry run: nothing applied).")
    return 0


commands.register("naukri-search")(Command(
    "naukri-search", "Search Naukri and print matching jobs (no apply)",
    _run_search, _configure_dry_live, needs_context=True))


# ----------------------------------------------------------------- naukri-apply
def _run_apply(ctx: AppContext, args: argparse.Namespace) -> int:
    from ...browser.naukri.apply import NaukriApplier
    from ...browser.naukri.jobs import NaukriJobSource
    from ...features.naukri.runner import NaukriRunner

    _apply_overrides(args, ctx)
    source = NaukriJobSource(ctx)
    applier = NaukriApplier(ctx)
    runner = NaukriRunner(ctx, source, applier)
    if args.limit:
        runner.max_new = args.limit
    s = runner.run()
    print(result_summary(s))
    return 0


commands.register("naukri-apply")(Command(
    "naukri-apply", "Search, score and apply to Naukri jobs (respects min_score + daily cap)",
    _run_apply, _configure_dry_live, needs_context=True))


# --------------------------------------------------------------- naukri-run-daily
def _run_run_daily(ctx: AppContext, args: argparse.Namespace) -> int:
    """One daily cycle: login -> profile-refresh (if due) -> search + apply."""
    from ...browser.naukri.apply import NaukriApplier
    from ...browser.naukri.jobs import NaukriJobSource
    from ...browser.naukri.session import ensure_logged_in
    from ...features.naukri.runner import NaukriRunner
    from ...naukri.refresh import refresh_profile
    from ...naukri.refresh import should_refresh

    _apply_overrides(args, ctx)

    # 1. login
    ensure_logged_in(ctx.driver)

    # 2. profile refresh (if due)
    refresh_due, reason = should_refresh(ctx.repo, ctx.settings.naukri.refresh_min_hours)
    if refresh_due:
        print("Profile refresh due — refreshing...")
        refresh_profile(ctx, dry_run=ctx.dry_run)
    else:
        print(f"Profile refresh skipped: {reason}")

    # 3. search + apply
    source = NaukriJobSource(ctx)
    applier = NaukriApplier(ctx)
    runner = NaukriRunner(ctx, source, applier)
    if args.limit:
        runner.max_new = args.limit
    s = runner.run()
    print(result_summary(s))
    return 0


commands.register("naukri-run-daily")(Command(
    "naukri-run-daily", "Full daily cycle: login -> profile refresh -> search + apply",
    _run_run_daily, _configure_dry_live, needs_context=True))


# ------------------------------------------------------------------- naukri-report
def _run_report(ctx: AppContext, args: argparse.Namespace) -> int:
    from ...reporting.report import today_report
    repo = ctx.repo
    print(today_report(repo, ctx.settings.naukri.daily_cap))
    from datetime import datetime
    from datetime import timedelta

    from ...naukri.storage import recent_by_status

    since = (datetime.now() - timedelta(days=6)).strftime("%Y-%m-%d")
    rows = recent_by_status(repo, since)
    print("\nLast 7 days by status:")
    for r in rows:
        print(f"  {r['status']}: {r['n']}")
    return 0


commands.register("naukri-report")(Command(
    "naukri-report", "Found/filtered/applied/external/failed counts for today + last 7 days",
    _run_report, needs_context=True))


# ------------------------------------------------------------------ pipeline stage
class NaukriStage:
    name = "naukri"
    description = "Search fresh Naukri jobs, score them and apply up to the daily cap"

    def run(self, ctx: AppContext) -> StageResult:
        from ...browser.naukri.apply import NaukriApplier
        from ...browser.naukri.jobs import NaukriJobSource
        from ...browser.naukri.session import ensure_logged_in
        from ...features.naukri.runner import NaukriRunner

        ensure_logged_in(ctx.driver, ctx.settings.naukri.verification_timeout_s)
        source = NaukriJobSource(ctx)
        applier = NaukriApplier(ctx)
        runner = NaukriRunner(ctx, source, applier)
        s = runner.run()
        return StageResult(self.name, True, {
            "seen": s.seen, "applied": s.applied, "dry_run_ok": s.dry_run_ok,
            "skipped": s.skipped, "external": s.external, "failed": s.failed,
            "needs_review": s.needs_review}, s.stopped)


stages.register("naukri")(NaukriStage())
