"""Naukri login / session handling.

Strategy (most robust first):
  1. the persistent Chrome profile is already logged in -> nothing to do
  2. credentials in .env -> fill the login form
  3. otherwise (captcha, OTP, checkpoint) -> WAIT for you to finish in the
     visible browser, then continue automatically. No pyautogui pop-ups.

Zero imports from the LinkedIn code: reuses the shared browser helpers and
`make_driver` from `jobpilot.browser.driver`.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from selenium.webdriver.common.by import By

from ...exceptions import ManualInterventionRequired
from ...settings import env
from ..helpers import pause
from . import selectors as S

log = logging.getLogger(__name__)

_LOGIN_URL = S.LOGIN_URL


def is_logged_in(driver) -> bool:
    """True if we are on a normal Naukri page (job pages included).

    Only the login/authwall/checkpoint URLs mean "not logged in" — job listing
    URLs do not contain /mnjuser, so checking for that alone used to pause for
    a human on every job page.
    """
    url = driver.current_url
    return "naukri.com" in url and not _blocked(url)


def needs_human(driver) -> bool:
    """True on captcha / OTP / security-check pages.

    Only strong markers count: a job page can contain the word "verification"
    in ordinary profile text, which used to pause every run for 300s.
    """
    url = driver.current_url.lower()
    if any(m in url for m in ("captcha", "checkpoint", "challenge", "authwall")):
        return True
    body = ""
    try:
        body = driver.find_element(By.TAG_NAME, "body").get_attribute("innerText") or ""
    except Exception:
        pass
    low = body.lower()
    return any(m in low for m in (
        "captcha", "unusual activity", "enter the code", "one-time password",
        "one time password", "security check", "verify your account",
    ))


def _blocked(url: str) -> bool:
    return any(m in url for m in ("login", "authwall", "captcha", "verify", "checkpoint", "logout"))


def wait_for_human(driver, timeout_s: int, reason: str) -> None:
    log.warning("ACTION NEEDED in the browser window: %s (waiting up to %ds)", reason, timeout_s)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not needs_human(driver) and is_logged_in(driver):
            log.info("manual step completed, continuing")
            return
        time.sleep(3)
    # Save a screenshot so you can see what the verification page looks like
    screenshot = save_screenshot(driver, "verification-timeout")
    raise ManualInterventionRequired(  # noqa: TRY003
        f"{reason}: not completed within {timeout_s}s (screenshot: {screenshot})")


def _fill_login(driver, email: str, password: str) -> None:
    log.info("logging in to Naukri with credentials from .env")
    driver.get(_LOGIN_URL)
    pause(2, 3)
    el = None
    for by, val in S.LOGIN_EMAIL:
        try:
            el = driver.find_element(by, val)
            if el:
                break
        except Exception:
            continue
    if el is None:
        raise RuntimeError("could not find the Naukri email field")  # noqa: TRY003
    el.clear()
    el.send_keys(email)

    el = None
    for by, val in S.LOGIN_PASSWORD:
        try:
            el = driver.find_element(by, val)
            if el:
                break
        except Exception:
            continue
    if el is None:
        raise RuntimeError("could not find the Naukri password field")  # noqa: TRY003
    el.clear()
    el.send_keys(password)

    for by, val in S.LOGIN_SUBMIT:
        try:
            btn = driver.find_element(by, val)
            if btn:
                btn.click()
                break
        except Exception:
            continue
    pause(2.5, 4)


def ensure_logged_in(driver, timeout_s: int = 300) -> None:
    """Make sure we have a live Naukri session, pausing for a human on OTP/captcha."""
    driver.get(_LOGIN_URL)
    pause(2, 3)

    if is_logged_in(driver):
        return

    email, password = env("NAUKRI_EMAIL"), env("NAUKRI_PASSWORD")
    if email and password:
        try:
            _fill_login(driver, email, password)
        except Exception:  # layout changed -> fall back to manual login
            log.warning("could not fill the Naukri login form automatically", exc_info=True)
        pause(2.5, 4)

    if not is_logged_in(driver) or needs_human(driver):
        wait_for_human(driver, timeout_s, "log in to Naukri / solve OTP or captcha")


def guard(driver, timeout_s: int = 300) -> None:
    """Call between page loads: pauses for a human if a checkpoint appears."""
    if needs_human(driver) or not is_logged_in(driver):
        wait_for_human(driver, timeout_s, "Naukri is asking for verification")


def save_screenshot(driver, tag: str) -> str | None:
    """Save a screenshot to logs/screenshots/ and return the path (best effort)."""
    try:
        screenshots = Path("logs/screenshots")
        screenshots.mkdir(parents=True, exist_ok=True)
        path = screenshots / f"naukri_{tag}_{int(time.monotonic())}.png"
        driver.save_screenshot(str(path))
        log.info("screenshot saved: %s", path)
        return str(path)
    except Exception as exc:  # pragma: no cover - best effort
        log.debug("could not save screenshot: %s", exc)
        return None
