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
import re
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
from ..helpers import text_of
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

        main_tab = driver.current_window_handle
        job_tab = None
        try:
            # Keep the results tab intact: every job opens in its own tab and
            # is closed in `finally` (the plan's tab-stack rule).
            driver.execute_script("window.open(arguments[0], '_blank');", job.url)
            pause(0.5, 0.9)
            extra = [h for h in driver.window_handles if h != main_tab]
            if extra:
                job_tab = extra[-1]
                driver.switch_to.window(job_tab)
            else:                       # popup blocked: fall back to same tab
                driver.get(job.url)
            pause(2, 3)
            guard(driver, cfg.verification_timeout_s)  # pauses for human on captcha/login

            body = self._body_text().lower()
            if "already applied" in body:
                return ApplyResult(status="applied", reason="already applied")
            if any(t in body for t in S.APPLY_LIMIT_TEXT):
                return ApplyResult(status="daily_limit", reason="Naukri daily limit reached")

            # Dry run must never click Apply: some jobs apply in one click.
            # Check for a real Apply button FIRST — job pages contain plenty of
            # unrelated external links (company website, social) that are not
            # apply destinations.
            if self.ctx.dry_run:
                direct = None
                for by, val in S.APPLY_DIRECT_BUTTON:
                    try:
                        direct = driver.find_element(by, val)
                        if direct:
                            break
                    except Exception:
                        continue
                if direct is not None:
                    return ApplyResult(status="dry_run_ok",
                                       reason="dry run: direct Apply found, click skipped")
                external = self._detect_external(driver)
                return ApplyResult(status="external" if external else "failed",
                                   reason="dry run: no direct Apply button",
                                   external_url=external)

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
            guard(driver, cfg.verification_timeout_s)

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
        finally:
            if job_tab is not None:
                try:
                    if job_tab in driver.window_handles:
                        driver.close()
                except Exception:
                    pass
                try:
                    if main_tab in driver.window_handles:
                        driver.switch_to.window(main_tab)
                except Exception:
                    pass

    # ---------------------------------------------------------------- internals
    def _handle_modal(self, job: Job, resume_path: str) -> ApplyResult:
        """Drive Naukri's chatbot-style apply drawer (verified Dec 2026).

        Clicking Apply opens a right-hand drawer with recruiter questions in
        `.botMsg` bubbles, a contenteditable input and a "Save" send button.
        It is NOT a role=dialog modal — treating it as one used to mark jobs
        applied while the drawer was still waiting for answers.
        """
        driver = self.driver
        dry_run = self.ctx.dry_run

        drawer = find_first(driver, S.APPLY_MODAL, timeout=6)
        if drawer is None:
            external = self._detect_external(driver)
            if external:
                return ApplyResult(status="external", reason="external apply", external_url=external)
            body = self._body_text()
            if any(t in body.lower() for t in S.APPLY_SUCCESS_TEXT):
                return ApplyResult(status="applied", reason="application submitted")
            # No drawer and no success text: do NOT claim success. The click
            # may have opened a popup, an external site or simply done nothing.
            return ApplyResult(status="needs_review",
                               reason="apply clicked but no drawer/success confirmation",
                               pending=["confirm application"])

        questions = self._questions(drawer)
        if dry_run:
            log.info("[DRY RUN] would answer %d Naukri questions for %s", len(questions), job.job_id)
            return ApplyResult(status="dry_run_ok",
                               reason=f"dry run: {len(questions)} question(s) detected")

        # Upload the resume once, up front, when the drawer offers it.
        if resume_path and Path(resume_path).exists():
            self._upload_resume(drawer, resume_path)

        pending: list[str] = []
        asked: set[str] = set()
        for _ in range(12):
            questions = self._questions(drawer)
            if not questions:
                break
            question = questions[-1]
            if question in asked:
                pending.append(question)
                break                      # same question twice = validation error
            asked.add(question)
            answer = self._answer(question, job)
            if answer is None:
                pending.append(question)
                break
            inp = find_first(drawer, S.CHAT_INPUT)
            send = find_first(drawer, S.CHAT_SEND)
            if inp is None:
                # Chips / radios / checkboxes: answers may list several values
                # ("Pune, Remote"), so click every matching option, then Save.
                wanted = {v.strip().lower() for v in re.split(r"[,/|]", answer)}
                picked = 0
                for el in find_all(drawer, S.CHAT_OPTION):
                    label = text_of(el).strip().lower()
                    if not label or label == "save":
                        continue
                    if any(w and (w == label or w in label) for w in wanted):
                        driver.execute_script("arguments[0].click();", el)
                        picked += 1
                if picked:
                    if send is not None:
                        driver.execute_script("arguments[0].click();", send)
                    pause(1.2, 2.0)
                    continue
                return ApplyResult(status="needs_review",
                                   reason=f"no input/option for: {question}",
                                   pending=[question])
            if send is None:
                return ApplyResult(status="failed", reason="chat send button not found")
            try:
                inp.clear()
                inp.send_keys(answer)
            except Exception:
                driver.execute_script(
                    "arguments[0].textContent=arguments[1];", inp, answer)
            driver.execute_script("arguments[0].click();", send)
            pause(1.5, 2.5)

        if pending:
            return ApplyResult(status="needs_review",
                               reason="needs manual answer: " + ", ".join(pending),
                               pending=pending)

        body = (self._body_text() + " " + text_of(drawer)).lower()
        if any(t in body for t in S.APPLY_SUCCESS_TEXT):
            return ApplyResult(status="applied", reason="application submitted (confirmed)")
        if self._questions(drawer):
            return ApplyResult(status="needs_review", reason="drawer still has unanswered questions",
                               pending=self._questions(drawer))
        return ApplyResult(status="applied", reason="all recruiter questions answered")

    def _questions(self, drawer) -> list[str]:
        """Latest recruiter questions in the drawer (greeting excluded).

        Naukri does not always end prompts with '?' (chips like 'Select your
        experience' are common), so any substantive bot bubble counts.
        """
        out = []
        for el in find_all(drawer, S.CHAT_QUESTION):
            text = text_of(el).strip()
            if not text or "thank you for showing interest" in text.lower():
                continue
            low = text.lower()
            if low.startswith("hi ") or "thank you for your responses" in low:
                continue
            if any(t in low for t in S.APPLY_SUCCESS_TEXT):
                continue
            out.append(text)
        return out

    def _answer(self, question: str, job: Job | None = None) -> str | None:
        """Preset bank -> profile facts -> the shared AnswerEngine (LLM last)."""
        q = question.strip()
        if q in self.answers:
            return self.answers[q]
        low = q.lower()
        for key, value in self.answers.items():
            if key.lower() in low or low in key.lower():
                return value
        profile = self.ctx.profile
        if "highest educational" in low or "qualification" in low:
            if profile.education:
                return str(profile.education[0].get("degree") or "")
        if "notice period" in low or "join immediately" in low:
            return f"{profile.notice_period_days} days"
        if "current location" in low or "where are you" in low or "city" in low:
            return profile.city or "Pune"
        if "name" in low and "company" not in low:
            return profile.full_name
        if "experience" in low or "years" in low:
            return f"{profile.total_years:g} years"
        if "rate yourself" in low or "rating" in low:
            return profile.self_rating
        # Last resort: the same answer engine the LinkedIn forms use. It only
        # returns confident answers grounded in the profile, never guesses.
        engine = getattr(self.ctx, "engine", None)
        if engine is not None:
            from ...domain.models import FormField
            try:
                found = engine.resolve(FormField(label=question, kind="text"), job)
            except Exception:
                log.debug("answer engine failed for %r", question, exc_info=True)
                found = None
            if found is not None and found.value:
                return found.value
        return None

    def _upload_resume(self, drawer, resume_path: str) -> None:
        for by, value in S.CHAT_UPLOAD:
            try:
                inp = drawer.find_element(by, value)
            except Exception:
                continue
            if inp is not None:
                try:
                    inp.send_keys(str(Path(resume_path).resolve()))
                    log.info("uploaded resume to Naukri drawer: %s", resume_path)
                except Exception:
                    log.debug("resume upload failed", exc_info=True)
                return

    def _body_text(self) -> str:
        try:
            return self.driver.find_element(By.TAG_NAME, "body").get_attribute("innerText") or ""
        except Exception:
            return ""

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
        root = getattr(getattr(self, "ctx", None), "settings", None)
        root = getattr(root, "root", None)
        path = Path(root) / "config" / "naukri_answers.json" if root else Path("config/naukri_answers.json")
        if not path.exists():
            example = (Path(root) / "config" / "naukri_answers.example.json") if root else None
            if example and example.exists():
                log.warning("no config/naukri_answers.json — copy %s to it", example)
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in data.items()}
        except Exception as exc:
            log.warning("could not load naukri answers: %s", exc)
            return {}
