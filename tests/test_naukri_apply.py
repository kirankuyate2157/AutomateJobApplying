"""Naukri apply drawer: questions get answered, dry run never clicks Apply."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from unittest.mock import patch

from jobpilot.browser.naukri.apply import NaukriApplier
from jobpilot.domain.models import Job
from jobpilot.settings import Settings

JOB = Job(job_id="N1", title="Software Engineer", company="Acme",
          url="https://www.naukri.com/job-listings-software-engineer-acme-N1")


class _El:
    def __init__(self, text: str = ""):
        self.text = text

    def get_attribute(self, name):
        return self.text if name == "innerText" else None


def _ctx(dry_run: bool = False):
    s = Settings()
    s.naukri.dry_run = dry_run
    return SimpleNamespace(
        driver=MagicMock(), settings=s, dry_run=dry_run,
        profile=SimpleNamespace(
            full_name="Kiran Kuyate", city="Pune", notice_period_days=15,
            total_years=3, self_rating="8",
            education=[{"degree": "Bachelor's in Computer Science and Engineering"}],
        ),
    )


class NaukriApplierTests(unittest.TestCase):
    def test_preset_answers_are_loaded(self):
        answers = NaukriApplier(_ctx()).answers
        self.assertIn("What is your highest educational qualification?", answers)
        self.assertTrue(any("professional qualification" in k for k in answers))

    @patch("jobpilot.browser.naukri.apply.pause")
    @patch("jobpilot.browser.naukri.apply.guard")
    def test_dry_run_never_clicks_apply(self, _guard, _pause):
        ctx = _ctx(dry_run=True)
        btn = MagicMock()
        btn.get_attribute.return_value = "https://www.naukri.com/apply"
        ctx.driver.find_element.return_value = btn
        result = NaukriApplier(ctx).apply(JOB)
        self.assertEqual(result.status, "dry_run_ok")
        ctx.driver.get.assert_called_once_with(JOB.url)
        # only the page load + element lookups; no JS click
        for call in ctx.driver.execute_script.call_args_list:
            self.assertNotIn("click()", str(call))

    @patch.object(NaukriApplier, "_detect_external", return_value=None)
    @patch("jobpilot.browser.naukri.apply.pause")
    @patch("jobpilot.browser.naukri.apply.guard")
    @patch("jobpilot.browser.naukri.apply.find_all")
    @patch("jobpilot.browser.naukri.apply.find_first")
    def test_chat_drawer_questions_are_answered(self, first, many, _guard, _pause, _external):
        ctx = _ctx()
        drawer = MagicMock()
        inp = MagicMock()
        send = MagicMock()

        def first_fn(root, selectors, timeout=0.0):
            if selectors is not None and "ChatbotContainer" in str(selectors):
                return drawer
            if "contenteditable" in str(selectors):
                return inp
            if "sendMsg" in str(selectors):
                return send
            return None

        first.side_effect = first_fn
        many.return_value = [_El("What is your highest educational qualification?")]
        btn = MagicMock()
        btn.get_attribute.return_value = "https://www.naukri.com/apply"
        ctx.driver.find_element.return_value = btn
        ctx.driver.execute_script.return_value = None

        result = NaukriApplier(ctx).apply(JOB)
        self.assertIn(result.status, ("applied", "needs_review"))
        # The education answer must have been typed into the chat input.
        self.assertTrue(any("Bachelor" in str(c) for c in inp.send_keys.call_args_list))
        self.assertTrue(send is not None)


if __name__ == "__main__":
    unittest.main()
