#!/usr/bin/env python3
"""Inspect today's LinkedIn post DOM and report the pattern that actually works.

LinkedIn rotates its hashed CSS classes every few weeks. This script opens a
content-search page (or the feed), finds the post boxes using the stable
structural detector, and prints:

  * which strategy found the posts
  * the stable keys (URN / activity id / permalink) of each post
  * the hash classes currently on the page

Use it when the scraper suddenly reports "0 containers": if the detector still
finds posts, no code change is needed. If it does not, the `hot_classes` output
shows the fresh CSS to add to `selectors.POST_CONTAINERS`.

Examples:
    .venv/bin/python scripts/inspect_post_dom.py
    .venv/bin/python scripts/inspect_post_dom.py --keyword "hiring python developer"
    .venv/bin/python scripts/inspect_post_dom.py --feed
    .venv/bin/python scripts/inspect_post_dom.py --headless
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from jobpilot.browser.driver import make_driver  # noqa: E402
from jobpilot.browser.linkedin.post_patterns import PostDetector  # noqa: E402
from jobpilot.browser.linkedin.post_patterns import dom_signature  # noqa: E402
from jobpilot.browser.linkedin.posts import search_url  # noqa: E402
from jobpilot.browser.linkedin.session import ensure_logged_in  # noqa: E402
from jobpilot.browser.linkedin.session import guard  # noqa: E402
from jobpilot.settings import Settings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keyword", default="", help="keyword to search (default: first configured)")
    parser.add_argument("--feed", action="store_true", help="inspect linkedin.com/feed instead")
    parser.add_argument("--headless", action="store_true", help="run Chrome headless")
    parser.add_argument("--scrolls", type=int, default=2, help="scroll rounds before inspecting")
    args = parser.parse_args(argv)

    settings = Settings.load(ROOT / "config/settings.yaml")
    if args.headless:
        settings.browser.headless = True
    driver = make_driver(settings)
    try:
        ensure_logged_in(driver)
        if args.feed:
            driver.get("https://www.linkedin.com/feed/")
        else:
            keyword = args.keyword or (settings.posts.keywords or ["hiring python developer"])[0]
            driver.get(search_url(keyword, settings.posts.date_filter))
        time.sleep(4)
        guard(driver)

        detector = PostDetector(driver)
        containers: list = []
        for _ in range(max(1, args.scrolls)):
            containers = detector.find()
            if containers:
                break
            driver.execute_script(
                "var e=document.querySelector('div[class*=\"scaffold-finite-scroll__scroll-container\"]')"
                "||document.scrollingElement; e.scrollTop=e.scrollHeight;"
            )
            time.sleep(2)

        signature = dom_signature(driver, containers)
        print(json.dumps({"strategy": detector.last_strategy or "none", **signature}, indent=2))

        hot = signature["hot_classes"]
        if hot:
            print("\nIf the detector found 0 posts, add this to the END of POST_CONTAINERS:")
            print(f'    CSS("div.{hot[0]["cls"]}"),  # discovered {time.strftime("%Y-%m-%d")}')
        return 0 if containers else 1
    finally:
        driver.quit()


if __name__ == "__main__":
    raise SystemExit(main())
