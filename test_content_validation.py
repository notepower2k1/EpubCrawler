import unittest
from unittest.mock import patch

from web_to_epub import (
    CHAPTER_FETCH_ATTEMPTS,
    content_minimum,
    fetch_js_chapter_with_retry,
    validate_content_text,
)


class FakePage:
    def __init__(self, html):
        self.html = html
        self.goto_calls = 0

    def goto(self, *_args, **_kwargs):
        self.goto_calls += 1

    def content(self):
        return self.html

    def wait_for_timeout(self, _milliseconds):
        pass


class ContentValidationTests(unittest.TestCase):
    def test_bootstrap_minimum_is_500_characters(self):
        self.assertFalse(validate_content_text("x" * 499, [])[0])
        self.assertTrue(validate_content_text("x" * 500, [])[0])

    def test_adaptive_minimum_is_quarter_of_rolling_median(self):
        lengths = [1000, 2000]
        self.assertEqual(content_minimum(lengths), 375)
        self.assertFalse(validate_content_text("x" * 374, lengths)[0])
        self.assertTrue(validate_content_text("x" * 375, lengths)[0])

    def test_loading_placeholder_is_rejected_even_when_long(self):
        text = "Waiting for content to load " + ("x" * 1000)
        valid, reason, *_ = validate_content_text(text, [])
        self.assertFalse(valid)
        self.assertEqual(reason, "loading placeholder detected")

    def test_retries_until_page_content_is_valid(self):
        page = FakePage("<html><title>Chapter</title><div id='content'>" + ("x" * 600) + "</div></html>")
        validated_lengths = []
        readiness_results = [
            (False, "loading placeholder detected", 30, 500),
            (False, "loading placeholder detected", 30, 500),
            (True, "", 600, 500),
        ]

        with patch("web_to_epub.wait_for_valid_page_content", side_effect=readiness_results):
            result, skipped = fetch_js_chapter_with_retry(
                page, "https://example.com/chapter-1", "Chapter 1", "#content", 0, validated_lengths
            )

        self.assertIsNone(skipped)
        self.assertEqual(result[0], "Chapter 1")
        self.assertEqual(page.goto_calls, CHAPTER_FETCH_ATTEMPTS)
        self.assertEqual(validated_lengths, [600])

    def test_persistent_loading_content_is_skipped_after_all_attempts(self):
        page = FakePage("<html><div id='content'>Waiting for content to load</div></html>")
        failed_readiness = (False, "loading placeholder detected", 31, 500)

        with patch("web_to_epub.wait_for_valid_page_content", return_value=failed_readiness):
            result, skipped = fetch_js_chapter_with_retry(
                page, "https://example.com/chapter-2", "Chapter 2", "#content", 0, []
            )

        self.assertIsNone(result)
        self.assertEqual(page.goto_calls, CHAPTER_FETCH_ATTEMPTS)
        self.assertEqual(skipped["attempts"], CHAPTER_FETCH_ATTEMPTS)
        self.assertEqual(skipped["reason"], "loading placeholder detected")

    def test_initial_pass_can_queue_a_failure_without_retrying_in_place(self):
        page = FakePage("<html><div id='content'>Waiting for content to load</div></html>")
        failed_readiness = (False, "loading placeholder detected", 31, 500)

        with patch("web_to_epub.wait_for_valid_page_content", return_value=failed_readiness):
            result, skipped = fetch_js_chapter_with_retry(
                page, "https://example.com/chapter-3", "Chapter 3", "#content", 0, [], max_attempts=1
            )

        self.assertIsNone(result)
        self.assertEqual(page.goto_calls, 1)
        self.assertEqual(skipped["attempts"], 1)


if __name__ == "__main__":
    unittest.main()
