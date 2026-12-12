"""History/restart/export and EPUB browser integration, isolated from user data."""
import base64
import importlib
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from ebooklib import epub
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

from job_store import JobStore


class LibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        os.environ["WEBTOEPUB_DATA_DIR"] = cls.temp.name
        cls.server = importlib.import_module("server")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()
        os.environ.pop("WEBTOEPUB_DATA_DIR", None)

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=self.temp.name))
        s = self.server
        s.jobs.clear()
        s.job_parameters.clear()
        s.job_chapters.clear()
        s.job_cancel_events.clear()
        s.history = JobStore(self.root / "history.sqlite3")
        for attr, name in [("OUTPUT_DIR", "output"), ("CHECKPOINT_DIR", "checkpoints"), ("LOG_DIR", "logs")]:
            path = self.root / name
            path.mkdir()
            setattr(s, attr, path)
        self.client = s.app.test_client()

    def make_job(self, status="done"):
        s = self.server
        s.jobs["book1"] = {"status": status, "config": {"book_title": "Truyện kiểm tra", "url": "https://story.test/book/"},
                          "output": str(s.OUTPUT_DIR / "book1.epub"), "format": "epub",
                          "total": 2, "progress": 1, "completed": 1, "retry_queue": []}
        s.job_parameters["book1"] = {"content_selector": ".content", "cookies": "SECRET",
                                    "delay": 0, "requires_js": False, "cdp_url": ""}
        s.save_chapter_checkpoint("book1", 0, ("Chương 1", "<p>Chương đã lưu</p>", "https://story.test/1", "Chương 1"))
        s.persist_job("book1")

    def make_epub(self):
        s = self.server
        book = epub.EpubBook()
        book.set_identifier("test")
        book.set_title("Truyện kiểm tra")
        book.set_language("vi")
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aC1sAAAAASUVORK5CYII=")
        book.add_item(epub.EpubItem(uid="pic", file_name="images/test.png", media_type="image/png", content=png))
        chapters = []
        for n in (1, 2):
            ch = epub.EpubHtml(title=f"Chương {n}", file_name=f"chapter{n}.xhtml")
            ch.content = f'<h1>Chương {n}</h1><p>Nội dung EPUB {n}</p><p>Tiếng Việt: Đặng Thượng Chi Đào — “Nguyệt minh thiên lý”.</p><img src="images/test.png"/><script>parent.attacked=true</script>'
            book.add_item(ch)
            chapters.append(ch)
        book.toc = chapters
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = ["nav", *chapters]
        epub.write_epub(str(s.OUTPUT_DIR / "book1.epub"), book)
        return png

    def test_local_api_and_imported_quality(self):
        self.assertEqual(self.client.get("/api/books", headers={"Origin": "https://other.test"}).status_code, 403)
        self.assertEqual(self.client.get("/api/books", headers={"Host": "other.test"}).status_code, 403)
        origin = "chrome-extension://" + "a" * 32
        self.assertEqual(self.client.get("/api/books", headers={"Origin": origin}).status_code, 200)
        self.make_epub()
        with (self.server.OUTPUT_DIR / "book1.epub").open("rb") as book:
            result = self.client.post("/api/books/import", data={"file": (book, "test.epub")})
        self.assertEqual(result.status_code, 200, result.json)
        key = result.json["job_id"]
        base = "/api/crawl/" + key
        items = self.client.get(base + "/chapters").json["items"]
        row = next(item for item in items if item["name"] == "Chương 1")
        self.assertEqual(row["image_count"], 1)
        self.assertNotIn("missing-image", row["flags"])
        self.assertIn("Nội dung EPUB", self.client.get(base + "/chapters/" + str(row["index"])).json["content_html"])
        self.assertIn(b"data: ", self.client.get(base + "/events").data)
        self.assertEqual(self.client.get(base + "/editor").status_code, 200)

    def test_restart_history_and_legacy_import(self):
        self.make_job("running")
        s = self.server
        s.save_skipped_checkpoint("book1", {"index": 1, "name": "Chương 2", "url": "https://story.test/2", "reason": "timeout"})
        stamp = s.jobs["book1"]["created_at"]
        self.assertNotIn("SECRET", (s.history.load()["book1"]["parameters"]).values())
        s.jobs.clear()
        s.job_parameters.clear()
        s.restore_history()
        self.assertEqual(s.jobs["book1"]["status"], "interrupted")
        self.assertEqual(s.jobs["book1"]["created_at"], stamp)
        self.assertEqual(s.jobs["book1"]["completed"], 1)
        self.assertEqual(s.jobs["book1"]["retry_queue"][0]["reason"], "timeout")
        self.assertEqual(s.job_parameters["book1"]["cookies"], "")
        self.assertEqual(self.client.get("/api/jobs").json["total"], 1)
        self.assertEqual(self.client.get("/api/crawl/book1/chapters/0").json["content_html"], "<p>Chương đã lưu</p>")
        # An older checkpoint folder with no job database must remain discoverable.
        s.save_chapter_checkpoint("legacy", 0, ("Old", "<p>Old</p>", "https://story.test/old", "Old"))
        s.restore_history()
        self.assertIn("legacy", s.jobs)

    def test_export_after_restart(self):
        self.make_job("cancelled")
        s = self.server
        s.jobs.clear()
        s.job_chapters.clear()
        s.restore_history()
        response = self.client.post("/api/crawl/book1/export")
        self.assertEqual(response.status_code, 200)
        deadline = time.monotonic() + 10
        while s.jobs["book1"]["status"] == "exporting" and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual(s.jobs["book1"]["status"], "done")
        with self.client.get("/api/download/book1") as download:
            self.assertEqual(download.status_code, 200)
        s.jobs.clear()
        s.restore_history()
        self.assertTrue(self.client.get("/api/crawl/book1").json["has_output"])
        self.assertEqual(self.client.get("/api/crawl/book1/epub").json["title"], "Truyện kiểm tra")

    def test_history_filters_pagination_and_export_guard(self):
        self.make_job("running")
        s = self.server
        for number in range(60):
            s.jobs[f"past{number}"] = {
                "status": "done", "config": {"book_title": f"Lịch sử {number}"},
                "output": str(s.OUTPUT_DIR / f"past{number}.epub"),
                "created_at": "2026-01-01", "format": "epub",
            }
        self.assertEqual(len(self.client.get("/api/jobs").json["items"]), 50)
        self.assertEqual(len(self.client.get("/api/jobs?page=1").json["items"]), 11)
        self.assertEqual(self.client.get("/api/jobs?status=running").json["total"], 1)
        self.assertEqual(self.client.get("/api/jobs?q=past").json["total"], 60)
        self.assertEqual(self.client.get("/api/jobs?page=bad").status_code, 400)
        self.assertEqual(self.client.post("/api/crawl/book1/export").status_code, 409)
        self.assertEqual(self.client.get("/api/crawl/book1/epub").status_code, 404)

    def test_library_groups_attempts_without_merging_different_stories(self):
        self.make_job()
        self.make_epub()
        s = self.server
        s.jobs["sample"] = {
            "status": "done", "test_only": True, "created_at": "2099-01-01",
            "config": {"source_url": "https://story.test/book/?page=2#chapters",
                       "url": "https://story.test/book/chapter-1", "book_title": "Chương đọc thử"},
            "output": str(s.OUTPUT_DIR / "sample.epub"),
        }
        s.jobs["failed"] = {
            "status": "error: timeout", "created_at": "2098-01-01", "completed": 2, "total": 10,
            "config": {"url": "https://story.test/book", "book_title": "Truyện kiểm tra"},
            "output": str(s.OUTPUT_DIR / "failed.epub"),
        }
        data = self.client.get("/api/books").json
        self.assertEqual(data["total"], 1)
        book = data["items"][0]
        self.assertEqual(book["title"], "Truyện kiểm tra")
        self.assertEqual(book["job_id"], "failed")
        self.assertEqual(book["epub_job_id"], "book1")
        self.assertEqual(len(book["attempts"]), 3)
        self.assertEqual(self.client.get("/api/books?status=error").json["total"], 1)
        self.assertEqual(self.client.get("/api/books?q=kiểm").json["total"], 1)
        s.jobs["other"] = {
            "status": "done", "config": {"url": "https://story.test/other/", "book_title": "Truyện kiểm tra"},
            "output": str(s.OUTPUT_DIR / "other.epub"),
        }
        self.assertEqual(self.client.get("/api/books").json["total"], 2)
        self.assertEqual(self.client.get("/api/books?page=bad").status_code, 400)

    def test_legacy_sources_are_recovered_from_logs(self):
        s = self.server
        for job_id in ("oldbook", "oldsample"):
            s.save_chapter_checkpoint(job_id, 0, ("Chương 1", "<p>Text</p>", "https://story.test/book/1", "Chương 1"))
        (s.LOG_DIR / "oldbook.log").write_text("START all-chapters url=https://story.test/book/ site=story.test\n", encoding="utf-8")
        (s.LOG_DIR / "oldsample.log").write_text("START test-crawl url=https://story.test/book/1 source=https://story.test/book/ site=story.test\n", encoding="utf-8")
        s.restore_history()
        data = self.client.get("/api/books").json
        self.assertEqual(data["total"], 1)
        self.assertEqual(len(data["items"][0]["attempts"]), 2)
        self.assertTrue(s.jobs["oldsample"]["test_only"])

    def test_epub_assets_and_reader_in_browser(self):
        self.make_job()
        png = self.make_epub()
        self.server.jobs["sample"] = {
            "status": "done", "test_only": True, "created_at": "2099-01-01",
            "config": {"source_url": "https://story.test/book/", "book_title": "Chương 1"},
            "output": str(self.server.OUTPUT_DIR / "sample.epub"),
        }
        response = self.client.get("/api/crawl/book1/epub")
        self.assertEqual(response.status_code, 200)
        index = next(ch["index"] for ch in response.json["chapters"] if ch["title"] == "Chương 1")
        data = self.client.get(f"/api/crawl/book1/epub/chapters/{index}").json
        self.assertNotIn("<script", data["content_html"])
        self.assertIn("/epub/images/", data["content_html"])
        self.assertEqual(self.client.get("/api/crawl/book1/epub/images/EPUB/images/test.png").data, png)
        self.assertEqual(self.client.get("/api/crawl/book1/epub/images/META-INF/container.xml").status_code, 404)
        http = make_server("127.0.0.1", 0, self.server.app, threaded=True)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": 1024, "height": 768})
                failures = []
                page.on("pageerror", lambda error: failures.append(str(error)))
                base = f"http://127.0.0.1:{http.server_port}"
                page.goto(base + "/dashboard")
                expect(page.locator(".job")).to_have_count(1)
                expect(page.locator(".job h2")).to_have_text("Truyện kiểm tra")
                expect(page.locator(".attempt")).to_have_count(2)
                expect(page.locator(".attempt").first).not_to_be_visible()
                page.locator(".job summary").click()
                page.evaluate("refresh()")
                expect(page.locator(".job details")).to_have_attribute("open", "")
                page.screenshot(path=str(Path(tempfile.gettempdir()) / "webtoepub-library.png"))
                page.get_by_role("link", name="Đọc EPUB", exact=True).click()
                expect(page.locator("#title")).to_have_text("Truyện kiểm tra")
                page.locator("#chapters").select_option(str(index))
                expect(page.frame_locator("#frame").locator("body")).to_contain_text("Nội dung EPUB 1")
                expect(page.frame_locator("#frame").locator("body")).to_contain_text("Tiếng Việt: Đặng Thượng Chi Đào — “Nguyệt minh thiên lý”.")
                self.assertTrue(page.frame_locator("#frame").locator("body").evaluate(
                    "node => getComputedStyle(node).fontFamily").startswith("Arial"))
                page.frame_locator("#frame").locator("img").evaluate("img => img.decode()")
                self.assertFalse(page.evaluate("Boolean(window.attacked)"))
                page.locator("#larger").click()
                page.locator("#next").click()
                expect(page.frame_locator("#frame").locator("body")).to_contain_text("Nội dung EPUB 2")
                page.reload()
                expect(page.frame_locator("#frame").locator("body")).to_contain_text("Nội dung EPUB 2")
                page.set_viewport_size({"width": 390, "height": 844})
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                page.screenshot(path=str(Path(tempfile.gettempdir()) / "webtoepub-reader.png"))
                self.assertEqual(failures, [])
                browser.close()
        finally:
            http.shutdown()
            http.server_close()


if __name__ == "__main__":
    unittest.main()
