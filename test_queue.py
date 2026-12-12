"""Offline integration tests for queued downloads and checkpoint reuse."""
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import test_library
from book_editor import EditorStore
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server


class QueueTests(unittest.TestCase):
    setUpClass = classmethod(test_library.LibraryTests.setUpClass.__func__)
    tearDownClass = classmethod(test_library.LibraryTests.tearDownClass.__func__)
    setUp = test_library.LibraryTests.setUp

    def submit(self, name):
        response = self.client.post("/api/crawl", json={
            "url": f"https://story.test/{name}/", "site": "story.test",
            "chapter_list_selector": "a", "content_selector": "article",
            "book_title": name, "delay": 0, "cookies": "session=SECRET",
        })
        self.assertEqual(response.status_code, 200)
        return response.json["job_id"]

    def wait_idle(self):
        for _ in range(500):
            with self.server.queue_lock:
                if not self.server.waiting_books and not self.server.worker_running:
                    return
            time.sleep(.02)
        self.fail("Queue did not finish")

    @patch("server.crawl_mode")
    def test_queue_in_browser(self, crawl):
        release = threading.Event()
        def run(*args, **kwargs):
            release.wait(20)
            return []
        crawl.side_effect = run
        http = make_server("127.0.0.1", 0, self.server.app, threaded=True)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{http.server_port}"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("dialog", lambda dialog: dialog.accept())
                self.submit("first")
                key = self.submit("second")
                page.goto(base + "/dashboard")
                expect(page.get_by_text("Vị trí trong hàng đợi: 1")).to_be_visible()
                page.get_by_role("button", name="Hủy lượt chờ").click()
                page.get_by_role("button", name="Tiếp tục tải").click()
                expect(page.locator("#statusLine")).to_contain_text("Vị trí 1")
                self.assertNotIn(key, page.url)
                release.set()
                self.wait_idle()
                expect(page.locator("#updateButton")).to_be_visible()
                self.assertEqual(errors, [])
                browser.close()
        finally:
            release.set()
            self.wait_idle()
            http.shutdown()
            http.server_close()
            thread.join()

    @patch("server.crawl_mode")
    def test_queue_cancel_and_advance_after_failure(self, crawl):
        entered, release = threading.Event(), threading.Event()
        def run(url, *args, **kwargs):
            if url.endswith("/first/"):
                entered.set()
                release.wait(10)
                raise RuntimeError("offline")
            return []
        crawl.side_effect = run
        first = self.submit("first")
        self.assertTrue(entered.wait(5))
        try:
            second = self.submit("second")
            last = self.submit("last")
            self.assertEqual(self.client.get(f"/api/crawl/{last}").json["queue_position"], 2)
            self.assertEqual(self.client.post(f"/api/crawl/{second}/cancel").json["status"], "cancelled")
            self.assertEqual(self.client.get(f"/api/crawl/{last}").json["queue_position"], 1)
        finally:
            release.set()
            self.wait_idle()
        self.assertEqual(crawl.call_count, 2)
        self.assertTrue(self.server.jobs[first]["status"].startswith("error"))
        self.assertEqual(self.server.jobs[last]["status"], "done")

    @patch("web_to_epub.get_all_pagination_pages")
    @patch("web_to_epub.fetch_chapter")
    def test_resume_restart_then_update(self, fetch, pages):
        s = self.server
        def index(count):
            return [("https://story.test/book/", "".join(
                f'<a href="{i}">Chapter {i}</a>' for i in range(1, count+1)))]
        pages.return_value = index(2)
        fetch.side_effect = lambda url, name, *a, **kw: (name, f"<p>Prose {name}</p>", url, name)
        key = self.submit("book")
        self.wait_idle()
        self.assertEqual(s.jobs[key]["status"], "done")
        original = Path(s.jobs[key]["output"]).read_bytes()
        # Simulate a crash with just the first checkpoint persisted.
        (s.CHECKPOINT_DIR / key / "000001.html").unlink()
        s.jobs[key]["status"] = "running"
        s.persist_job(key)
        s.jobs.clear()
        s.job_parameters.clear()
        s.restore_history()
        self.assertTrue(self.client.get("/api/books").json["items"][0]["can_resume"])
        fetch.reset_mock()
        resume = self.client.post(f"/api/crawl/{key}/resume").json["job_id"]
        self.wait_idle()
        self.assertEqual(s.jobs[resume]["status"], "done")
        self.assertEqual(pages.call_count, 1)
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(fetch.call_args.args[0].endswith("/2"))
        self.assertEqual(fetch.call_args.kwargs["cookies"], "")
        draft = EditorStore(self.root / "edits" / resume, resume)
        draft.initialize({"title": "Edited"}, [dict(id="one", title="Edited title",
            url="https://story.test/book/1", content_html="<p>Edited text</p>")])
        pages.return_value = index(3)
        fetch.reset_mock()
        updated = self.client.post(f"/api/crawl/{resume}/update").json["job_id"]
        self.wait_idle()
        self.assertEqual(s.jobs[updated]["status"], "done")
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(fetch.call_args.args[0].endswith("/3"))
        self.assertEqual(s.jobs[updated]["reused"], 2)
        self.assertEqual(original, Path(s.jobs[key]["output"]).read_bytes())
        with ZipFile(s.jobs[updated]["output"]) as archive:
            contents = b"".join(archive.read(name) for name in archive.namelist())
            self.assertIn(b"Edited text", contents)
            self.assertIn(b"Prose Chapter 3", contents)

        def blocked(*args, pagination_status, **kwargs):
            pagination_status.update(reason="blocked")
            return index(1)
        pages.side_effect = blocked
        fetch.reset_mock()
        incomplete = self.client.post(f"/api/crawl/{updated}/update").json["job_id"]
        self.wait_idle()
        self.assertIn("Chưa quét hết", s.jobs[incomplete]["status"])
        self.assertTrue(s.actions(incomplete)["can_resume"])
        self.assertFalse(Path(s.jobs[incomplete]["output"]).exists())
        fetch.assert_not_called()
