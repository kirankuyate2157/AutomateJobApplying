"""Monotonic, small-step scrolling for LinkedIn's infinite scroll.

WHY
---
Jumping straight to ``scrollHeight`` renders only the posts near the bottom:
everything in between is never in the viewport, so LinkedIn never builds it.
It also makes the next round look like the page "went back to top" because the
reader scrolls each old post back into view. Instead we move down by ~70% of a
viewport per round and mark every post we have already read, so each round only
touches new posts below the current one.
"""

from __future__ import annotations

from typing import Any

from selenium.common.exceptions import WebDriverException

_SEEN_ATTR = "data-jobpilot-seen"

# One small downward step. Never scroll back up and never jump to the bottom.
_SCROLL_STEP_JS = """
var target = document.querySelector('div[class*="scaffold-finite-scroll__scroll-container"]')
  || document.querySelector('div.feed-container')
  || document.querySelector('div[role="feed"]')
  || document.scrollingElement;
var step = Math.max(400, Math.round(window.innerHeight * 0.7));
if (target && target.scrollHeight > target.clientHeight) {
  target.scrollTop = Math.min(target.scrollTop + step, target.scrollHeight);
} else {
  window.scrollBy(0, step);
}
return {
  top: target ? target.scrollTop : window.scrollY,
  height: target ? target.scrollHeight : document.body.scrollHeight
};
"""

_MARK_JS = "arguments[0].setAttribute(arguments[1], '1');"


def scroll_down_step(driver: Any) -> dict[str, Any]:
    """Move one small step DOWN and report the new scroll position."""
    try:
        return dict(driver.execute_script(_SCROLL_STEP_JS) or {})
    except (WebDriverException, TypeError):
        return {}


def mark_seen(driver: Any, element: Any) -> None:
    """Tag a post container so later rounds never scroll back to re-read it."""
    try:
        driver.execute_script(_MARK_JS, element, _SEEN_ATTR)
    except (WebDriverException, TypeError):
        pass


def is_seen(element: Any) -> bool:
    try:
        return (element.get_attribute(_SEEN_ATTR) or "") == "1"
    except (WebDriverException, TypeError):
        return False
