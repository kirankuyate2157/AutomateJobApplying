"""Chrome WebDriver factory.

WHY this is much simpler than the legacy open_chrome.py + windows-setup.bat:
Selenium >= 4.6 ships "Selenium Manager", which downloads the matching
chromedriver automatically. No manual driver installs, no PATH edits.

WHY a dedicated profile dir (data/chrome-profile): you log in to LinkedIn
once and the session persists, without touching your everyday Chrome profile
(which the legacy bot required you to close first).

Requires the optional extra:  pip install "jobpilot[browser]"
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from ..settings import Settings

log = logging.getLogger(__name__)


def _clear_stale_profile_locks(profile_dir: Path) -> None:
    """Remove Chrome's Singleton* symlinks when no browser holds them.

    After a crash or a forced kill Chrome leaves these behind and the next
    launch dies with "session not created: Chrome instance exited" (seen on
    2026-12-03). A live Chrome always has a real SingletonSocket target, so
    a dangling socket is safe to clean up.
    """
    socket = profile_dir / "SingletonSocket"
    try:
        if socket.is_symlink() and not Path(os.readlink(socket)).exists():
            for name in ("SingletonSocket", "SingletonCookie", "SingletonLock"):
                path = profile_dir / name
                if path.is_symlink() or path.exists():
                    path.unlink()
            log.warning("removed stale Chrome locks in %s", profile_dir)
    except OSError:  # pragma: no cover - filesystem edge cases
        pass


def make_driver(settings: Settings):
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
    except ImportError as exc:      # pragma: no cover - environment dependent
        raise RuntimeError("Selenium is not installed. Run: pip install 'jobpilot[browser]'") from exc

    cfg = settings.browser
    profile_dir = settings.path(cfg.user_data_dir)
    Path(profile_dir).mkdir(parents=True, exist_ok=True)
    _clear_stale_profile_locks(profile_dir)

    opts = Options()
    opts.add_argument(f"--user-data-dir={profile_dir}")
    opts.add_argument(f"--window-size={cfg.window_size}")
    opts.add_argument("--disable-notifications")
    opts.add_argument("--no-first-run")
    opts.add_argument("--disable-blink-features=AutomationControlled")   # fewer automation tells
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    if cfg.headless:
        opts.add_argument("--headless=new")
    log.info("starting Chrome (profile=%s, headless=%s)", profile_dir, cfg.headless)
    driver = webdriver.Chrome(options=opts)
    driver.set_page_load_timeout(cfg.page_load_timeout_s)
    return driver
