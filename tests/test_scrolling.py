"""Tests for monotonic, small-step LinkedIn scrolling."""

from __future__ import annotations

import unittest
from typing import Any

from jobpilot.browser.linkedin.posts import LinkedInPostSource
from jobpilot.browser.linkedin.scrolling import is_seen
from jobpilot.browser.linkedin.scrolling import mark_seen
from jobpilot.browser.linkedin.scrolling import scroll_down_step


class _Driver:
    def __init__(self, position: int = 0):
        self.position = position
        self.scripts: list[str] = []

    def execute_script(self, script: str, *args: Any):
        self.scripts.append(script)
        if "setAttribute" in script:
            args[0].seen = True
            return None
        if "window.innerHeight" in script and "scrollTop" in script:
            self.position += 400
            return {"top": self.position, "height": 5000}
        return None


class _Element:
    def __init__(self):
        self.seen = False

    def get_attribute(self, name: str):
        return "1" if name == "data-jobpilot-seen" and self.seen else None


class ScrollingTests(unittest.TestCase):
    def test_step_moves_down_without_jumping_to_bottom(self):
        driver = _Driver(1000)
        result = scroll_down_step(driver)
        self.assertEqual(driver.position, 1400)
        self.assertEqual(result["top"], 1400)
        self.assertLess(driver.position, 5000)  # never scrollHeight

    def test_seen_marks_persist_on_element(self):
        driver, element = _Driver(), _Element()
        self.assertFalse(is_seen(element))
        mark_seen(driver, element)
        self.assertTrue(is_seen(element))

    def test_scroll_feed_uses_one_step(self):
        driver = _Driver(500)
        source = LinkedInPostSource(type("Ctx", (), {"driver": driver, "settings": None})())
        source._scroll_feed(driver)
        self.assertEqual(len(driver.scripts), 1)
        self.assertEqual(driver.position, 900)


if __name__ == "__main__":
    unittest.main()
