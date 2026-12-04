"""Naukri apply flow: implements the `Applier` protocol.

Direct apply: click Apply and submit.
Redirect to a company site: log as "external" with the link, do not automate.
Questionnaire: answer from a saved answer file (not yet wired to Claude).
If a required question has no known answer, skip the job and log "needs manual answer". Never guess.

Random delays of 3-8s between actions. Stop immediately on captcha / unusual
activity / login prompt and raise ManualInterventionRequired.

Zero imports from LinkedIn code. Browser actions use selectors.py.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from selenium.webdriver.common.by import By

from ...core.context import AppContext
from ...domain.models import ApplyResult
from ...domain.models import Job
from ...exceptions import ApplyFailed
from ...exceptions import ManualInterventionRequired
from ..helpers import find_all
from ..helpers import find_first
from ..helpers import pause
from ..helpers import safe_click
from ..helpers import scroll_into_view
from . import selectors as S
from .session import guard
from .session import save_screenshot

log = logging.getLogger(__name__)


class NaukriApplier:
    def __init__(self, ctx: AppContext):
        self.ctx = ctx
        self.driver = ctx.driver
        self.cfg = ctx.settings.naukri
        self.answers = self._load_answers()

    # ---------------------------------------------------------------- protocol
    def apply(self, job: Job, resume_path: str = "") -> ApplyResult:
        cfg = self.cfg
        driver = self.driver

        # Human-like pacing before each application
        pause(cfg.delay_min_s, cfg.delay_max_s)

        try:
            driver.get(job.url)
            pause(2, 3)
            guard(driver)  # pauses for human on captcha/login

            # Dry run must never click Apply: some jobs apply in one click.
            if self.ctx.dry_run:
                external = self._detect_external(driver)
                return ApplyResult(
                    status="external" if external else "dry_run_ok",
                    reason="dry run: apply button click skipped",
                    external_url=external,
                )

            # Find the apply button on the job card / page
            apply_btn = None
            for by, val in S.APPLY_DIRECT_BUTTON:
                try:
                    apply_btn = driver.find_element(by, val)
                    if apply_btn:
                        break
                except Exception:
                    continue

            if apply_btn is None:
                # Maybe this job redirects to a company site
                external = self._detect_external(driver)
                if external:
                    return ApplyResult(status="external", reason="redirect to company site",
                                       external_url=external)
                return ApplyResult(status="failed", reason="apply button not found")

            # Detect if clicking leads to an external company site
            href = apply_btn.get_attribute("href") or ""
            if href and "naukri.com" not in href and href.startswith("http"):
                return ApplyResult(status="external", reason="external apply link",
                                   external_url=href)

            scroll_into_view(driver, apply_btn)
            safe_click(driver, apply_btn)
            pause(2, 3)
            guard(driver)

            # Handle the apply modal / questionnaire
            return self._handle_modal(job, resume_path)

        except ManualInterventionRequired:
            raise
        except ApplyFailed:
            raise
        except Exception as exc:  # log + screenshot, never crash silently
            try:
                save_screenshot(driver, f"apply-{job.job_id}")
            except Exception:
                pass
            log.error("apply failed for %s: %s", job.job_id, exc, exc_info=True)
            return ApplyResult(status="failed", reason=str(exc))

    # ---------------------------------------------------------------- internals
    def _handle_modal(self, job: Job, resume_path: str) -> ApplyResult:
        driver = self.driver
        dry_run = self.ctx.dry_run

        # Wait for the apply dialog
        modal = find_first(driver, S.APPLY_MODAL, timeout=5)
        if modal is None:
            # No modal: may have applied directly or opened external link
            external = self._detect_external(driver)
            if external:
                return ApplyResult(status="external", reason="external apply", external_url=external)
            return ApplyResult(status="dry_run_ok" if dry_run else "applied",
                               reason="apply clicked, no modal")

        if dry_run:
            log.info("[DRY RUN] would fill and submit Naukri application for %s", job.job_id)
            return ApplyResult(status="dry_run_ok", reason="dry run: submit skipped")

        # Fill questionnaire fields from saved answers
        pending = []
        for field_el in find_all(driver, S.QUESTION_FIELD):
            label_el = find_first(field_el, S.QUESTION_LABEL)
            label = label_el.text if label_el else ""
            answer = self.answers.get(label)
            if answer is None:
                # check required
                required = find_first(field_el, S.QUESTION_REQUIRED_MARK) is not None
                if required:
                    pending.append(label)
                continue
            self._fill_field(field_el, answer)

        if pending:
            return ApplyResult(status="needs_review", reason="needs manual answer: " + ", ".join(pending),
                               pending=pending)

        # Upload resume if an file input is present
        if resume_path and Path(resume_path).exists():
            for by, val in S.FILE_INPUT if hasattr(S, "FILE_INPUT") else []:
                try:
                    inp = driver.find_element(by, val)
                    if inp:
                        inp.send_keys(str(Path(resume_path).resolve()))
                        break
                except Exception:
                    continue

        # Submit
        submitted = False
        for by, val in S.SUBMIT_BUTTON:
            try:
                btn = driver.find_element(by, val)
                if btn:
                    safe_click(driver, btn)
                    submitted = True
                    break
            except Exception:
                continue

        if not submitted:
            return ApplyResult(status="failed", reason="submit button not found")

        pause(2, 3)
        # Check for success text
        body = ""
        try:
            body = driver.find_element(By.TAG_NAME, "body").get_attribute("innerText") or ""
        except Exception:
            pass
        if any(t in body.lower() for t in S.APPLY_SUCCESS_TEXT):
            return ApplyResult(status="applied", reason="application submitted")
        return ApplyResult(status="applied", reason="submit clicked (success text not confirmed)")

    def _detect_external(self, driver) -> str | None:
        """Return an external URL if the apply action redirects off Naukri."""
        try:
            for by, val in S.EXTERNAL_APPLY_LINK:
                els = driver.find_elements(by, val)
                for el in els:
                    href = el.get_attribute("href") or ""
                    if href and "naukri.com" not in href:
                        return href
        except Exception:
            pass
        return None

    def _fill_field(self, field_el, answer: str) -> None:
        """Fill a single question field with a known answer."""
        try:
            inputs = field_el.find_elements(By.TAG_NAME, "input")
            if inputs:
                inp = inputs[0]
                inp.clear()
                inp.send_keys(answer)
                return
            textareas = field_el.find_elements(By.TAG_NAME, "textarea")
            if textareas:
                textareas[0].clear()
                textareas[0].send_keys(answer)
                return
            selects = field_el.find_elements(By.TAG_NAME, "select")
            if selects:
                from selenium.webdriver.support.ui import Select
                Select(selects[0]).select_by_visible_text(answer)
                return
        except Exception:
            log.debug("could not fill field", exc_info=True)

    def _load_answers(self) -> dict[str, str]:
        """Load saved Q&A from config/naukri_answers.json (key = question label).

        Format: {"What is your notice period?": "15", ...}
        Populate this manually; the module never guesses.
        """
        path = Path("config/naukri_answers.json")
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in data.items()}
        except Exception as exc:
            log.warning("could not load naukri answers: %s", exc)
            return {}
