"""Naukri profile-refresh logic.

Re-uploads the resume PDF and rotates the resume headline to keep the profile
fresh (Naukri ranks recently-updated profiles higher). Pure orchestration:
the browser actions live in `browser/naukri/session.py` + `selectors.py`, the
record lives in `storage.db.Repository`.

Idempotent: skips if the last refresh was under `refresh_min_hours` ago.
Never repeats the same headline back to back.
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..core.context import AppContext
from ..storage.db import Repository

log = logging.getLogger(__name__)


def should_refresh(repo: Repository, min_hours: int) -> tuple[bool, str]:
    """Return (should_refresh, reason). Skips if refreshed recently."""
    row = repo.last_profile_update()
    if row is None:
        return True, "no previous refresh recorded"
    from datetime import datetime
    updated = datetime.fromisoformat(row["updated_at"])
    age_h = (datetime.now() - updated).total_seconds() / 3600.0
    if age_h < min_hours:
        return False, f"last refreshed {age_h:.1f}h ago (< {min_hours}h min)"
    return True, f"last refreshed {age_h:.1f}h ago"


def next_headline(variants: list[str], last: str | None) -> str:
    """Pick the next headline variant, never repeating the last one back to back."""
    if not variants:
        return ""
    if last is None or last not in variants:
        return variants[0]
    idx = variants.index(last)
    return variants[(idx + 1) % len(variants)]


def refresh_profile(ctx: AppContext, dry_run: bool = False) -> dict:
    """Run one Naukri profile refresh.

    Returns a dict with: refreshed, headline, resume_path, reason, screenshot.
    In dry_run the resume upload / headline save is NOT performed.
    """
    cfg = ctx.settings.naukri
    repo: Repository = ctx.repo

    ok, reason = should_refresh(repo, cfg.refresh_min_hours)
    if not ok:
        log.info("profile refresh skipped: %s", reason)
        return {"refreshed": False, "headline": "", "resume_path": cfg.resume_path,
                "reason": reason, "screenshot": None}

    last_row = repo.last_profile_update()
    last_headline = last_row["headline"] if last_row else None
    headline = next_headline(cfg.headline_variants, last_headline)
    resume_path = str(ctx.settings.path(cfg.resume_path)) if cfg.resume_path else ""

    result: dict = {
        "refreshed": False, "headline": headline, "resume_path": resume_path,
        "reason": "", "screenshot": None,
    }

    if dry_run:
        log.info("[DRY RUN] would refresh Naukri profile: headline=%r resume=%s", headline, resume_path)
        result["reason"] = "dry run: upload/save skipped"
        result["refreshed"] = True
        repo.record_profile_update(headline, resume_path, True, error="dry run")
        return result

    # --- live browser actions -------------------------------------------
    driver = ctx.driver
    from ..browser.naukri import selectors as S
    from ..browser.naukri.session import ensure_logged_in
    from ..browser.naukri.session import save_screenshot

    try:
        ensure_logged_in(driver)

        # Navigate to profile / dashboard
        driver.get(S.PROFILE_URL)
        from ..browser.helpers import pause
        pause(2, 3)

        # Rotate headline
        if headline:
            field = None
            for by, val in S.HEADLINE_FIELD:
                try:
                    field = driver.find_element(by, val)
                    if field:
                        break
                except Exception:
                    continue
            if field is not None:
                field.clear()
                field.send_keys(headline)
                log.info("headline set: %r", headline)
            else:
                log.warning("headline field not found (selector may need tuning)")

        # Re-upload resume
        if resume_path and Path(resume_path).exists():
            for by, val in S.RESUME_UPLOAD_INPUT:
                try:
                    inp = driver.find_element(by, val)
                    if inp:
                        inp.send_keys(str(Path(resume_path).resolve()))
                        log.info("resume uploaded: %s", resume_path)
                        break
                except Exception:
                    continue
            else:
                log.warning("resume file input not found (selector may need tuning)")

        # Save / update
        saved = False
        for by, val in S.PROFILE_SAVE_BUTTON:
            try:
                btn = driver.find_element(by, val)
                if btn:
                    btn.click()
                    saved = True
                    log.info("profile save clicked")
                    break
            except Exception:
                continue
        if not saved:
            log.warning("save button not found (selector may need tuning)")

        pause(2, 3)
        screenshot = save_screenshot(driver, "profile-refresh")
        result["screenshot"] = screenshot
        result["refreshed"] = True
        result["reason"] = "refreshed"
        repo.record_profile_update(headline, resume_path, True, screenshot=screenshot)
        log.info("Naukri profile refreshed: headline=%r", headline)

    except Exception as exc:  # log + screenshot, never crash silently
        screenshot = None
        try:
            screenshot = save_screenshot(driver, "profile-refresh-error")
        except Exception:
            pass
        result["reason"] = f"failed: {exc}"
        result["screenshot"] = screenshot
        repo.record_profile_update(headline, resume_path, False, error=str(exc), screenshot=screenshot)
        log.error("profile refresh failed: %s", exc, exc_info=True)

    return result
