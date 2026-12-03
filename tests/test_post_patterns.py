"""Tests for structural post detection (no live browser needed)."""

from __future__ import annotations

import unittest
from typing import Any

from selenium.webdriver.common.by import By

from jobpilot.browser.linkedin import selectors as S
from jobpilot.browser.linkedin.post_patterns import PostDetector
from jobpilot.browser.linkedin.post_patterns import PostKeys
from jobpilot.browser.linkedin.post_patterns import extract_post_keys
from jobpilot.browser.linkedin.post_patterns import post_text


class _ScriptedDriver:
    """execute_script returns whatever the test staged for a given script."""

    def __init__(self, results: dict[str, Any] | None = None):
        self.results = results or {}
        self.scripts: list[tuple[str, Any]] = []

    def execute_script(self, script: str, *args: Any):
        self.scripts.append((script, args))
        marker = "mode" if "mode" in script else "hooks" if "hooks" in script else "dirBlocks"
        return self.results.get(marker)

    def find_elements(self, by: str, value: str):
        return []


class DetectorTests(unittest.TestCase):
    def test_falls_through_to_structural_when_attributes_empty(self):
        driver = _ScriptedDriver({"mode": []})
        # no JS matches anywhere -> CSS fallback in selectors.py still returns []
        self.assertEqual(PostDetector(driver).find(), [])
        modes = [args[0] for _, args in driver.scripts if args]
        self.assertEqual(modes, ["attribute", "structural", "semantic", "hashed"])

    def test_remembers_working_strategy(self):
        driver = _ScriptedDriver({"mode": ["el-1", "el-2"]})
        detector = PostDetector(driver)
        self.assertEqual(detector.find(), ["el-1", "el-2"])
        self.assertEqual(detector.last_strategy, "attribute")
        # next call tries the winner first (and stops as soon as it works)
        detector.find()
        modes = [args[0] for _, args in driver.scripts if args]
        self.assertEqual(modes, ["attribute", "attribute"])

    def test_discovers_new_hash_without_hardcoding(self):
        class _DiscoverDriver:
            def __init__(self):
                self.scripts = []

            def execute_script(self, script, *args):
                self.scripts.append(script)
                if "counts = {}" in script:
                    return ["newxyz"]          # a hash family never seen in selectors.py
                if "querySelectorAll(selector)" in script:
                    return ["post-1", "post-2"]
                return []

        driver = _DiscoverDriver()
        detector = PostDetector(driver)
        self.assertEqual(detector.find(), ["post-1", "post-2"])
        self.assertEqual(detector.last_strategy, "discovered")

    def test_first_strategy_with_results_wins(self):
        driver = _ScriptedDriver({"mode": ["post"]})
        detector = PostDetector(driver)
        detector.find()
        self.assertEqual(detector.last_strategy, "attribute")


class KeyTests(unittest.TestCase):
    def test_urn_key_matches_existing_db_format(self):
        keys = PostKeys(urn="urn:li:activity:7245991234")
        self.assertEqual(keys.key, "urn_li_activity_7245991234")
        self.assertEqual(keys.activity_id, "7245991234")
        self.assertEqual(keys.url, "https://www.linkedin.com/feed/update/urn:li:activity:7245991234")

    def test_permalink_fallback_key(self):
        keys = PostKeys(permalink="/feed/update/urn:li:ugcPost:123?x=1")
        self.assertTrue(keys.key)
        self.assertEqual(keys.url, "https://www.linkedin.com/feed/update/urn:li:ugcPost:123?x=1")

    def test_extract_keys_and_text_from_script(self):
        driver = _ScriptedDriver({
            "hooks": {"urn": "urn:li:activity:42", "permalink": "", "hooks": {"data-urn": "urn:li:activity:42"}},
            "dirBlocks": "We are hiring! Send CV to hr@example.com",
        })
        keys = extract_post_keys(driver, object())
        self.assertEqual(keys.key, "urn_li_activity_42")
        self.assertEqual(post_text(driver, object()), "We are hiring! Send CV to hr@example.com")


class SelectorTests(unittest.TestCase):
    def test_hash_classes_are_not_the_first_container_selector(self):
        first_by, first_value = S.POST_CONTAINERS[0]
        self.assertEqual(first_by, By.CSS_SELECTOR)
        self.assertNotIn("hcbayq", first_value)
        self.assertIn("data-urn", first_value)

    def test_feed_aliases_exist(self):
        self.assertIs(S.FEED_CONTAINERS, S.POST_CONTAINERS)
        self.assertIs(S.FEED_TEXT, S.POST_TEXT)
        self.assertTrue(S.LOAD_MORE_BUTTON)

    def test_text_selector_uses_dir_auto(self):
        self.assertTrue(any("dir='auto'" in value for _, value in S.POST_TEXT))


if __name__ == "__main__":
    unittest.main()
