"""Book editor API and browser tests; all data stays in temporary directories."""
import base64
import importlib
import os
import re
import tempfile
import threading
import time
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from ebooklib import epub
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

from job_store import JobStore


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aC1sAAAAASUVORK5CYII=")
TEXT = "Tiếng Việt: Đặng Thượng Chi Đào — Nguyệt minh thiên lý."


class EditorApiTests(unittest.TestCase):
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
        s.job_chapters.clear()
        s.job_parameters.clear()
        s.history = JobStore(self.root / "history.sqlite3")
        for attr, name in (("OUTPUT_DIR", "output"), ("CHECKPOINT_DIR", "checkpoints"), ("LOG_DIR", "logs")):
            path = self.root / name
            path.mkdir()
            setattr(s, attr, path)
        s.jobs["source"] = {
            "status": "done", "format": "epub", "output": str(s.OUTPUT_DIR / "source.epub"),
            "config": {"book_title": "Truyện gốc", "url": "https://story.test/book/"},
            "total": 2, "completed": 2, "progress": 2,
        }
        for n in (0, 1):
            html = f"<p>{TEXT}</p><p>© <b>Mộng</b> Truyện</p><p>Nội dung © Mộng Truyện trong câu phải giữ.</p>"
            s.save_chapter_checkpoint("source", n, (f"Chương {n + 1}", html, f"https://story.test/book/{n}", f"Chương {n + 1}"))
        s.persist_job("source")
        self.client = s.app.test_client()
        self.base = "/api/crawl/source/editor"

    def get(self, suffix=""):
        response = self.client.get(self.base + suffix)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def mutate(self, suffix, data, method="post"):
        response = getattr(self.client, method)(self.base + suffix, json=data)
        self.assertLess(response.status_code, 300, response.json)
        return response.json

    def wait_export(self, job_id):
        deadline = time.monotonic() + 15
        while self.server.jobs[job_id]["status"] == "exporting" and time.monotonic() < deadline:
            time.sleep(.03)
        self.assertEqual(self.server.jobs[job_id]["status"], "done")

    def wait_condition(self, predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.03)
        self.fail("Expected backend change did not complete")

    def fixture_epub(self, job_id, documents, assets=()):
        book = epub.EpubBook()
        book.set_identifier(job_id)
        book.set_title("Truyện gốc")
        book.set_language("vi")
        chapters = []
        for n, (title, content) in enumerate(documents):
            chapter = epub.EpubHtml(title=title, file_name=f"ch{n}.xhtml", lang="vi")
            chapter.content = content
            book.add_item(chapter)
            chapters.append(chapter)
        for name, media, content in assets:
            book.add_item(epub.EpubItem(uid=name, file_name=name, media_type=media, content=content))
        book.toc = chapters
        book.add_item(epub.EpubNav())
        book.add_item(epub.EpubNcx())
        book.spine = ["nav", *chapters]
        output = self.server.OUTPUT_DIR / f"{job_id}.epub"
        epub.write_epub(str(output), book)
        if job_id not in self.server.jobs:
            self.server.jobs[job_id] = {**self.server.jobs["source"], "output": str(output)}
        return output

    def test_stale_epub_never_replaces_checkpoint_prose(self):
        self.fixture_epub("source", [("Chương 1", "<p>Old EPUB prose</p>"), ("A different title", "<p>Old second chapter</p>")])
        self.get()
        for chapter_id in ("c000000", "c000001"):
            html = self.get("/chapters/" + chapter_id)["content_html"]
            self.assertIn(TEXT, html)
            self.assertNotIn("Old", html)

    def test_crawl_metadata_round_trip(self):
        from web_to_epub import create_output_multi
        info = dict(author="Tác giả Việt", cover_url="https://story.test/cover.png")
        with patch("web_to_epub.download_image_asset", return_value=(PNG, "image/png", ".png")):
            create_output_multi("Tên sách", [("Chương 1", "<p>Đoạn đầu</p>", "")],
                                self.server.jobs["source"]["output"], book_info=info)
        meta = self.get()["metadata"]
        self.assertEqual((meta["title"], meta["author"]), ("Tên sách", "Tác giả Việt"))
        self.assertEqual(self.client.get(self.base + "/assets/" + meta["cover"]).data, PNG)

    def test_raw_epub_leading_text_preserved_and_missing_checkpoint_reported(self):
        output = self.fixture_epub("epubonly", [("Chương 1", "<p>Placeholder</p>")])
        changed = BytesIO()
        with zipfile.ZipFile(output) as source, zipfile.ZipFile(changed, "w") as target:
            for info in source.infolist():
                data = source.read(info.filename)
                if info.filename == "EPUB/ch0.xhtml":
                    data = ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><body>'
                            'Chữ đầu trước đoạn.<p>Đoạn tiếp theo.</p></body></html>').encode("utf-8")
                target.writestr(info, data)
        output.write_bytes(changed.getvalue())
        original = output.read_bytes()
        other = "/api/crawl/epubonly/editor"
        self.assertEqual(self.client.get(other).status_code, 200)
        rows = self.client.get(other + "/chapters").json["items"]
        content = self.client.get(other + "/chapters/" + rows[0]["id"]).json["content_html"]
        self.assertIn("Chữ đầu trước đoạn.", content)
        self.assertIn("Đoạn tiếp theo.", content)
        self.assertEqual(output.read_bytes(), original)
        missing = self.server.CHECKPOINT_DIR / "source" / "000000.html"
        missing.unlink()
        response = self.client.get(self.base)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Thiếu nội dung", response.json["error"])

    def test_missing_checkpoint_recovered_from_matching_epub(self):
        self.fixture_epub("source", [("Chương 1", f"<p>{TEXT}</p>"), ("Chương 2", f"<p>{TEXT}</p>")])
        (self.server.CHECKPOINT_DIR / "source" / "000000.html").unlink()
        self.get()
        self.assertEqual(self.get("/chapters")["total"], 2)
        self.assertIn(TEXT, self.get("/chapters/c000000")["content_html"])

    def test_unsupported_embedded_image_is_reported_and_export_requires_review(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>'
        self.fixture_epub("epubonly", [("Chương 1", f'<p>{TEXT}</p><img src="picture.svg"/>')], [("picture.svg", "image/svg+xml", svg)])
        other = "/api/crawl/epubonly/editor"
        response = self.client.get(other)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json["warnings"])
        state = response.json
        rows = self.client.get(other + "/chapters").json["items"]
        chapter_url = other + "/chapters/" + rows[0]["id"]
        content = self.client.get(chapter_url).json["content_html"]
        self.assertIn("Ảnh chưa nhập được", content)
        self.assertEqual(self.client.post(other + "/export", json={"revision": state["revision"]}).status_code, 400)
        response = self.client.put(chapter_url, json={"revision": state["revision"], "content_html": f"<p>{TEXT}</p>"})
        self.assertEqual(response.status_code, 200)
        exported = self.client.post(other + "/export", json={"revision": response.json["revision"]})
        self.assertEqual(exported.status_code, 202)
        self.wait_export(exported.json["job_id"])

    def test_saved_draft_syncs_all_readers_and_download(self):
        original = (self.server.CHECKPOINT_DIR / "source" / "000000.html").read_bytes()
        state = self.get()
        self.mutate("/chapters/c000000", {"revision": state["revision"],
            "content_html": f"<p>{TEXT}</p><p>Đã làm sạch</p>"}, "put")
        base = "/api/crawl/source"
        index = self.client.get(base + "/epub").json
        position = next(row["index"] for row in index["chapters"] if row["title"] == "Chương 1")
        content = self.client.get(base + "/epub/chapters/" + str(position)).json["content_html"]
        self.assertIn("Đã làm sạch", content)
        self.assertNotIn("Mộng", content)
        rows = self.client.get(base + "/chapters").json["items"]
        row = next(item for item in rows if item["name"] == "Chương 1")
        preview = self.client.get(base + "/chapters/" + str(row["index"])).json["content_html"]
        self.assertEqual(preview, content)
        with self.client.get("/api/download/source") as response:
            self.assertEqual(response.status_code, 200)
            from zipfile import ZipFile
            from io import BytesIO
            with ZipFile(BytesIO(response.data)) as archive:
                self.assertIn("Đã làm sạch".encode(), b"".join(archive.read(n) for n in archive.namelist()))
        state = self.get()
        self.mutate("/chapters/c000000", {"revision": state["revision"],
            "content_html": "<p>Chỉnh lần hai</p>"}, "put")
        self.assertIn("Chỉnh lần hai", self.client.get(base + "/epub/chapters/" + str(position)).json["content_html"])
        self.assertEqual(original, (self.server.CHECKPOINT_DIR / "source" / "000000.html").read_bytes())

    def test_unedited_draft_leaves_checkpoints_and_exports_untouched(self):
        from book_sync import saved_draft

        self.get()
        self.assertIsNone(saved_draft(vars(self.server), "source"))
        chapters = self.client.get("/api/crawl/source/chapters")
        self.assertEqual(chapters.status_code, 200)
        self.assertEqual(chapters.json["items"][0]["url"], "https://story.test/book/0")
        self.assertEqual(list(self.server.OUTPUT_DIR.glob(".draft-source-*.epub")), [])
        status = self.client.get("/api/crawl/source")
        self.assertEqual(status.status_code, 200)
        self.assertFalse(status.json["has_draft"])
        self.assertFalse(status.json["has_output"])
        self.assertIsNone(status.json["draft_error"])

    def test_saved_draft_syncs_cover_title_and_cleans_old_files(self):
        book = epub.EpubBook()
        book.set_identifier("source")
        book.set_title("Truyện gốc")
        book.set_language("vi")
        book.set_cover("cover.png", PNG)
        ch = epub.EpubHtml(title="Chương 1", file_name="ch0.xhtml", lang="vi")
        ch.content = "<p>Bản cũ trên đĩa</p>"
        book.add_item(ch)
        book.toc = [ch]
        book.add_item(epub.EpubNav())
        book.add_item(epub.EpubNcx())
        book.spine = ["nav", ch]
        epub.write_epub(str(self.server.OUTPUT_DIR / "source.epub"), book)

        state = self.get()
        state = self.mutate("/chapters/c000000", {"revision": state["revision"],
            "content_html": "<p>Bản nháp lần 1</p>"}, "put")
        self.assertEqual(self.client.get("/api/crawl/source/epub").status_code, 200)
        draft_files = list(self.server.OUTPUT_DIR.glob(".draft-source-*.epub"))
        self.assertEqual([p.name for p in draft_files], [f".draft-source-{state['revision']}.epub"])

        state = self.mutate("/chapters/c000000", {"revision": state["revision"],
            "content_html": "<p>Bản nháp lần 2</p>"}, "put")
        self.assertEqual(self.client.get("/api/crawl/source/epub").status_code, 200)
        draft_files = list(self.server.OUTPUT_DIR.glob(".draft-source-*.epub"))
        self.assertEqual([p.name for p in draft_files], [f".draft-source-{state['revision']}.epub"])

        asset = self.client.post(self.base + "/assets", data={"file": (BytesIO(PNG), "new-cover.png")})
        self.assertEqual(asset.status_code, 200, asset.json)
        asset = asset.json
        state = self.mutate("/metadata", {"revision": state["revision"],
            "metadata": {"title": "Tên mới từ nháp", "cover": asset["id"]}}, "put")

        status = self.client.get("/api/crawl/source").json
        self.assertTrue(status["has_output"])
        self.assertTrue(status["has_draft"])
        self.assertEqual(status["draft_title"], "Tên mới từ nháp")
        self.assertIsNone(status["draft_error"])

        with self.client.get("/api/crawl/source/cover") as cover_resp:
            self.assertEqual(cover_resp.status_code, 200)
            self.assertEqual(cover_resp.data, PNG)

        library = self.client.get("/api/books").json
        self.assertEqual(library["items"][0]["title"], "Tên mới từ nháp")
        self.assertEqual(library["items"][0]["epub_job_id"], "source")
        self.assertIsNone(library["items"][0]["draft_error"])
        self.assertTrue(library["items"][0]["cover_version"])

        state = self.mutate("/metadata", {"revision": state["revision"], "metadata": {"cover": None}}, "put")
        self.assertEqual(self.client.get("/api/crawl/source/cover").status_code, 404)
        self.assertEqual(self.client.post("/api/crawl/source/export").status_code, 409)

    def test_exported_job_uses_own_epub_until_source_edited_again(self):
        state = self.get()
        state = self.mutate("/chapters/c000000", {"revision": state["revision"],
            "content_html": "<p>Nội dung xuất bản</p>"}, "put")
        exported = self.mutate("/export", {"revision": state["revision"]})
        export1 = exported["job_id"]
        self.wait_export(export1)

        index = self.client.get(f"/api/crawl/{export1}/epub")
        self.assertEqual(index.status_code, 200)
        self.assertEqual(index.json["revision"], f"{export1}.epub")
        self.assertFalse((self.server.OUTPUT_DIR / ".draft-source-1.epub").exists())
        self.assertEqual(list(self.server.OUTPUT_DIR.glob(".draft-source-*.epub")), [])

        state = self.mutate("/chapters/c000000", {"revision": state["revision"],
            "content_html": "<p>Nội dung sau khi xuất</p>"}, "put")
        updated_index = self.client.get(f"/api/crawl/{export1}/epub")
        self.assertEqual(updated_index.status_code, 200)
        self.assertEqual(updated_index.json["revision"], ".draft-source-2.epub")
        pos = next(row["index"] for row in updated_index.json["chapters"] if row["title"] == "Chương 1")
        chapter_data = self.client.get(f"/api/crawl/{export1}/epub/chapters/{pos}").json
        self.assertIn("Nội dung sau khi xuất", chapter_data["content_html"])

    def test_unexportable_draft_blocks_stale_readers_and_reports_error(self):
        self.fixture_epub("source", [("Chương 1", "<p>Bản cũ trên đĩa</p>")])
        state = self.get()
        state = self.mutate("/chapters/c000000", {"revision": state["revision"],
            "content_html": "<p>Bản đã sửa hợp lệ</p>"}, "put")
        self.mutate("/chapters", {"revision": state["revision"], "title": "Chương rỗng", "content_html": "<p></p>"})

        epub_resp = self.client.get("/api/crawl/source/epub")
        self.assertEqual(epub_resp.status_code, 400)
        self.assertNotIn("Bản cũ", epub_resp.get_data(as_text=True))
        self.assertEqual(self.client.get("/api/crawl/source/epub/chapters/0").status_code, 400)
        self.assertEqual(self.client.get("/api/crawl/source/chapters/0").status_code, 400)
        with self.client.get("/api/download/source") as dl_resp:
            self.assertEqual(dl_resp.status_code, 400)
            self.assertNotIn("Bản cũ", dl_resp.get_data(as_text=True))

        status = self.client.get("/api/crawl/source")
        self.assertEqual(status.status_code, 200)
        self.assertFalse(status.json["has_output"])
        self.assertTrue(status.json["has_draft"])
        self.assertTrue(status.json["draft_error"])

        chapters = self.client.get("/api/crawl/source/chapters")
        self.assertEqual(chapters.status_code, 200)
        self.assertEqual(chapters.json["items"], [])
        self.assertTrue(chapters.json["draft_error"])

        books = self.client.get("/api/books")
        self.assertEqual(books.status_code, 200)
        self.assertTrue(books.json["items"][0]["draft_error"])

    def test_edit_persistence_conflict_undo_and_original_untouched(self):
        original = (self.server.CHECKPOINT_DIR / "source" / "000000.html").read_bytes()
        state = self.get()
        rows = self.get("/chapters")
        self.assertEqual(rows["total"], 2)
        self.assertNotIn("content_html", rows["items"][0])
        state = self.mutate("/metadata", {"revision": state["revision"], "metadata": {"title": "Truyện chỉnh sửa", "author": "Tác giả"}}, "put")
        self.assertEqual(state["metadata"]["title"], "Truyện chỉnh sửa")
        stale = self.client.put(self.base + "/metadata", json={"revision": 0, "metadata": {"title": "Ghi đè"}})
        self.assertEqual(stale.status_code, 409)
        state = self.mutate("/chapters/c000000", {"revision": state["revision"], "title": "Tên chương mới",
            "content_html": f'<p onclick="alert(1)">{TEXT}</p><script>parent.attacked=true</script>'}, "put")
        html = self.get("/chapters/c000000")["content_html"]
        self.assertIn(TEXT, html)
        self.assertNotIn("onclick", html)
        self.assertNotIn("<script", html)
        state = self.mutate("/undo", {"revision": state["revision"]})
        self.assertEqual(self.get("/chapters/c000000")["title"], "Chương 1")
        state = self.mutate("/redo", {"revision": state["revision"]})
        self.assertEqual(self.get("/chapters/c000000")["title"], "Tên chương mới")
        self.assertEqual(self.get()["revision"], state["revision"])
        self.assertEqual((self.server.CHECKPOINT_DIR / "source" / "000000.html").read_bytes(), original)
        self.assertEqual(self.server.jobs["source"]["config"]["book_title"], "Truyện gốc")

    def test_clean_preview_scope_confirmation_and_stale_preview(self):
        state = self.get()
        params = {"revision": state["revision"], "find": "© Mộng Truyện", "replace": "", "mode": "line",
                  "case_sensitive": True, "chapter_ids": ["c000000"]}
        preview = self.mutate("/replace/preview", params)
        self.assertEqual(preview["match_count"], 1)
        self.assertEqual(preview["chapter_count"], 1)
        self.assertIn("Mộng", self.get("/chapters/c000000")["content_html"])
        self.assertEqual(self.client.post(self.base + "/replace/apply", json=params).status_code, 409)
        state = self.mutate("/replace/apply", {**params, "preview_token": preview["preview_token"]})
        html = self.get("/chapters/c000000")["content_html"]
        self.assertNotIn("<b>Mộng</b>", html)
        self.assertIn("Nội dung © Mộng Truyện trong câu phải giữ.", html)
        self.assertIn("<b>Mộng</b>", self.get("/chapters/c000001")["content_html"])
        self.assertEqual(self.client.post(self.base + "/replace/apply", json={**params, "preview_token": preview["preview_token"]}).status_code, 409)
        self.mutate("/undo", {"revision": state["revision"]})
        self.assertIn("<b>Mộng</b>", self.get("/chapters/c000000")["content_html"])

    def test_upload_export_new_book_and_epub_only_reedit(self):
        original = (self.server.CHECKPOINT_DIR / "source" / "000000.html").read_bytes()
        state = self.get()
        asset = self.client.post(self.base + "/assets", data={"file": (BytesIO(PNG), "cover.png")})
        self.assertEqual(asset.status_code, 200, asset.json)
        asset = asset.json
        self.assertEqual(self.client.get(asset["url"]).data, PNG)
        self.assertGreaterEqual(self.client.post(self.base + "/assets", data={"file": (BytesIO(b"<svg/>"), "bad.svg")}).status_code, 400)
        state = self.mutate("/metadata", {"revision": state["revision"], "metadata": {
            "title": "Sách đã sửa", "author": "Tác giả Việt", "translator": "Người dịch", "language": "vi", "description": "Giới thiệu", "cover": asset["id"]}}, "put")
        state = self.mutate("/chapters/c000000", {"revision": state["revision"], "content_html": f'<p>{TEXT}</p><img src="{asset["url"]}" alt="Ảnh mẫu">'}, "put")
        result = self.mutate("/export", {"revision": state["revision"]})
        self.assertNotEqual(result["job_id"], "source")
        self.wait_export(result["job_id"])
        job = self.server.jobs[result["job_id"]]
        book = epub.read_epub(job["output"])
        self.assertEqual(book.get_metadata("DC", "title")[0][0], "Sách đã sửa")
        self.assertEqual(book.get_metadata("DC", "creator")[0][0], "Tác giả Việt")
        self.assertTrue(book.get_metadata("DC", "contributor"))
        self.assertTrue(any(item.get_content() == PNG for item in book.get_items()))
        epub_index = self.client.get("/api/crawl/" + result["job_id"] + "/epub").json
        self.assertEqual(epub_index["chapters"][0]["title"], "Ảnh bìa")
        self.assertEqual((self.server.CHECKPOINT_DIR / "source" / "000000.html").read_bytes(), original)
        self.assertEqual(self.server.jobs["source"]["status"], "done")
        self.assertFalse((self.server.OUTPUT_DIR / "source.epub").exists())
        other = "/api/crawl/" + result["job_id"] + "/editor"
        response = self.client.get(other)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["metadata"]["title"], "Sách đã sửa")
        chapters = self.client.get(other + "/chapters").json
        self.assertEqual(chapters["total"], 2)
        first = self.client.get(other + "/chapters/" + chapters["items"][0]["id"]).json
        self.assertIn("/editor/assets/", first["content_html"])

    def test_active_source_guard_and_validation(self):
        self.server.jobs["source"]["status"] = "running"
        self.assertEqual(self.client.get(self.base).status_code, 409)
        self.server.jobs["source"]["status"] = "done"
        self.get()
        self.assertEqual(self.client.get(self.base + "/chapters?page=bad").status_code, 400)
        self.assertEqual(self.client.put(self.base + "/metadata", json={"metadata": {"title": "X"}}).status_code, 400)
        self.assertEqual(self.client.get("/api/crawl/missing/editor").status_code, 404)

    def test_add_move_exclude_and_prevent_empty_export(self):
        state = self.get()
        added = self.mutate("/chapters", {"revision": state["revision"], "title": "Ngoại truyện", "content_html": "<p></p>", "after_id": "c000000"})
        chapter_id = added["chapter_id"]
        self.assertEqual([row["id"] for row in self.get("/chapters")["items"]], ["c000000", chapter_id, "c000001"])
        self.assertEqual(self.client.post(self.base + "/export", json={"revision": added["revision"]}).status_code, 400)
        state = self.mutate("/chapters/" + chapter_id, {"revision": added["revision"], "content_html": "<p>Nội dung ngoại truyện.</p>"}, "put")
        state = self.mutate("/chapters/" + chapter_id + "/move", {"revision": state["revision"], "direction": "up"})
        self.assertEqual(self.get("/chapters")["items"][0]["id"], chapter_id)
        state = self.mutate("/chapters/c000001", {"revision": state["revision"], "excluded": True}, "put")
        self.assertEqual(state["included_count"], 2)
        self.assertTrue(self.get("/chapters/c000001")["excluded"])
        state = self.mutate("/undo", {"revision": state["revision"]})
        self.assertEqual(state["included_count"], 3)
        result = self.mutate("/export", {"revision": state["revision"]})
        self.wait_export(result["job_id"])
        index = self.client.get("/api/crawl/" + result["job_id"] + "/epub").json
        self.assertEqual(index["chapters"][1]["title"], "Ngoại truyện")

    def test_existing_epub_images_are_reused_without_network_or_overwrite(self):
        book = epub.EpubBook()
        book.set_identifier("original")
        book.set_title("Truyện gốc")
        book.set_language("vi")
        image = epub.EpubItem(uid="illustration", file_name="images/inside.png", media_type="image/png", content=PNG)
        book.add_item(image)
        chapters = []
        for n in (1, 2):
            chapter = epub.EpubHtml(title=f"Chương {n}", file_name=f"ch{n}.xhtml", lang="vi")
            html = (self.server.CHECKPOINT_DIR / "source" / f"{n - 1:06d}.html").read_text(encoding="utf-8")
            if n == 1:
                self.server.save_chapter_checkpoint("source", 0, ("Chương 1", html + '<img src="https://old.test/inside.png"/>', "https://story.test/book/0", "Chương 1"))
            chapter.content = f'<h1>Chương {n}</h1>' + html + ('<img src="images/inside.png"/>' if n == 1 else '')
            book.add_item(chapter)
            chapters.append(chapter)
        book.toc = chapters
        book.add_item(epub.EpubNav())
        book.add_item(epub.EpubNcx())
        book.spine = ["nav", *chapters]
        source_path = self.server.OUTPUT_DIR / "source.epub"
        epub.write_epub(str(source_path), book)
        original = source_path.read_bytes()
        with patch("web_to_epub.download_image_asset", side_effect=AssertionError("No image re-download expected")):
            state = self.get()
            self.assertIn("/editor/assets/", self.get("/chapters/c000000")["content_html"])
            result = self.mutate("/export", {"revision": state["revision"]})
            self.wait_export(result["job_id"])
        self.assertEqual(source_path.read_bytes(), original)
        library = self.client.get("/api/books").json
        self.assertEqual(library["total"], 1)
        self.assertEqual(len(library["items"][0]["attempts"]), 2)
        self.assertEqual(library["items"][0]["epub_job_id"], result["job_id"])

    def test_editor_browser_full_flow_and_responsive_layout(self):
        http = make_server("127.0.0.1", 0, self.server.app, threaded=True)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                origin = f"http://127.0.0.1:{http.server_port}"
                page.goto(origin + "/editor/source")
                expect(page.locator("#bookTitle")).to_have_value("Truyện gốc")
                page.locator("#bookTitle").fill("Sách biên tập tiếng Việt")
                page.locator("#bookAuthor").fill("Đặng Thượng Chi Đào")
                page.locator("#saveButton").click()
                self.wait_condition(lambda: self.get()["metadata"]["title"] == "Sách biên tập tiếng Việt" and self.get()["metadata"]["author"] == "Đặng Thượng Chi Đào")
                page.locator("#coverFile").set_input_files({"name": "cover.png", "mimeType": "image/png", "buffer": PNG})
                expect(page.locator("#coverDialog")).to_be_visible()
                page.locator("#coverMode").select_option("crop")
                page.locator("#confirmCoverButton").click()
                expect(page.locator("#coverDialog")).not_to_be_visible()
                expect(page.locator("#coverImage")).to_be_visible()
                page.locator("#coverImage").evaluate("image => image.decode()")
                page.locator("#tabChapters").click()
                page.locator(".chapter-open").first.click()
                expect(page.locator("#chapterTitle")).to_have_value("Chương 1")
                page.locator("#chapterTitle").fill("Chương đã chỉnh")
                page.locator("#saveButton").click()
                self.wait_condition(lambda: self.get("/chapters/c000000")["title"] == "Chương đã chỉnh")
                page.locator("#previewChapterButton").click()
                expect(page.frame_locator("#previewFrame").locator("body")).to_contain_text(TEXT)
                page.locator("#closePreviewButton").click()
                page.locator("#previewChapterButton").click()
                expect(page.frame_locator("#previewFrame").locator("body")).to_contain_text(TEXT)
                page.locator("#closePreviewButton").click()
                page.locator("#tabCleaner").click()
                page.locator("#findText").fill("© Mộng Truyện")
                page.locator("#replaceScope").select_option("all")
                page.locator("#replaceMode").select_option("line")
                expect(page.locator("#applyReplaceButton")).to_be_disabled()
                page.locator("#previewReplaceButton").click()
                expect(page.locator("#replaceResults")).to_be_visible()
                expect(page.locator("#applyReplaceButton")).to_be_enabled()
                self.assertIn("<b>Mộng</b>", self.get("/chapters/c000000")["content_html"])
                page.locator("#applyReplaceButton").click()
                expect(page.locator("#confirmDialog")).to_be_visible()
                page.locator("#confirmActionButton").click()
                self.wait_condition(lambda: "<b>Mộng</b>" not in self.get("/chapters/c000000")["content_html"])
                self.assertIn("Nội dung © Mộng Truyện trong câu phải giữ.", self.get("/chapters/c000000")["content_html"])
                page.locator("#undoButton").click()
                self.wait_condition(lambda: "<b>Mộng</b>" in self.get("/chapters/c000000")["content_html"])
                page.locator("#redoButton").click()
                self.wait_condition(lambda: "<b>Mộng</b>" not in self.get("/chapters/c000000")["content_html"])
                page.locator("#tabChapters").click()
                page.locator("#chapterImageFile").set_input_files({"name": "illustration.png", "mimeType": "image/png", "buffer": PNG})
                self.wait_condition(lambda: self.get("/chapters/c000000")["image_count"] == 1)
                for width in (1440, 1024, 768, 390, 320):
                    page.set_viewport_size({"width": width, "height": 900})
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width)
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.screenshot(path=str(Path(tempfile.gettempdir()) / "webtoepub-editor.png"), full_page=True)
                # Export must navigate to a new job and leave the source draft/checkpoint alone.
                page.locator("#exportButton").click()
                expect(page.locator("#confirmDialog")).to_be_visible()
                page.locator("#confirmActionButton").click()
                self.wait_condition(lambda: any(key != "source" for key in self.server.jobs))
                exported = next(key for key in self.server.jobs if key != "source")
                self.wait_export(exported)
                self.assertEqual(self.server.jobs["source"]["config"]["book_title"], "Truyện gốc")
                page.goto(origin + "/editor/source")
                expect(page.locator("#bookTitle")).to_have_value("Sách biên tập tiếng Việt")
                page.set_viewport_size({"width": 390, "height": 844})
                page.screenshot(path=str(Path(tempfile.gettempdir()) / "webtoepub-editor-mobile.png"), full_page=True)
                self.assertEqual(errors, [])
                browser.close()
        finally:
            http.shutdown()
            http.server_close()

    def test_editor_browser_conflict_preserves_unsaved_text(self):
        http = make_server("127.0.0.1", 0, self.server.app, threaded=True)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                first, second = browser.new_page(), browser.new_page()
                url = f"http://127.0.0.1:{http.server_port}/editor/source"
                first.goto(url)
                second.goto(url)
                expect(first.locator("#bookTitle")).to_have_value("Truyện gốc")
                expect(second.locator("#bookTitle")).to_have_value("Truyện gốc")
                first.locator("#bookTitle").fill("Đã lưu ở cửa sổ đầu")
                first.locator("#saveButton").click()
                self.wait_condition(lambda: self.get()["metadata"]["title"] == "Đã lưu ở cửa sổ đầu")
                second.locator("#bookTitle").fill("Bản đang nhập ở cửa sổ thứ hai")
                second.locator("#saveButton").click()
                expect(second.locator("#errorPanel")).to_be_visible()
                expect(second.locator("#bookTitle")).to_have_value("Bản đang nhập ở cửa sổ thứ hai")
                expect(second.locator("#exportButton")).to_be_disabled()
                self.assertEqual(self.get()["metadata"]["title"], "Đã lưu ở cửa sổ đầu")
                browser.close()
        finally:
            http.shutdown()
            http.server_close()

    def test_saved_draft_reader_dashboard_library_sync_and_invalid_state(self):
        self.fixture_epub("source", [("Chương 1", "<p>Bản cũ trên đĩa</p>")])
        state = self.get()
        state = self.mutate("/chapters/c000000", {"revision": state["revision"],
            "content_html": "<p>Nội dung bản mới</p>"}, "put")

        http = make_server("127.0.0.1", 0, self.server.app, threaded=True)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                errors = []
                origin = f"http://127.0.0.1:{http.server_port}"

                reader_page = browser.new_page(viewport={"width": 1440, "height": 900})
                reader_page.on("pageerror", lambda error: errors.append(str(error)))
                reader_page.goto(origin + "/reader/source")
                ch1_option = reader_page.locator("#chapters option", has_text="Chương 1")
                expect(ch1_option).to_be_attached()
                reader_page.locator("#chapters").select_option(ch1_option.get_attribute("value"))
                expect(reader_page.frame_locator("#frame").locator("body")).to_contain_text("Nội dung bản mới")

                added = self.mutate("/chapters", {"revision": state["revision"], "title": "Chương rỗng", "content_html": "<p></p>"})
                reader_page.evaluate("window.dispatchEvent(new Event('focus'))")
                expect(reader_page.locator("#title")).to_have_text("EPUB chưa sẵn sàng")
                expect(reader_page.locator("#exportTxt")).to_be_disabled()
                expect(reader_page.locator("#next")).to_be_disabled()
                expect(reader_page.locator("#status")).to_contain_text("Chương rỗng")
                frame_text = reader_page.frame_locator("#frame").locator("body").inner_text()
                self.assertNotIn("Nội dung bản mới", frame_text)
                self.assertNotIn("Bản cũ trên đĩa", frame_text)

                dash_page = browser.new_page(viewport={"width": 1440, "height": 900})
                dash_page.on("pageerror", lambda error: errors.append(str(error)))
                dash_page.goto(origin + "/dashboard/source")
                expect(dash_page.locator("#readEpubButton")).to_be_hidden()
                expect(dash_page.locator("#downloadButton")).to_have_class(re.compile(r"\bdisabled\b"))
                expect(dash_page.locator("#editBookButton")).to_be_visible()
                expect(dash_page.locator("#statusLine")).to_contain_text("EPUB chưa được xuất lại từ bản chỉnh sửa")
                dash_page.set_viewport_size({"width": 390, "height": 844})
                self.assertTrue(dash_page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

                lib_page = browser.new_page(viewport={"width": 1440, "height": 900})
                lib_page.on("pageerror", lambda error: errors.append(str(error)))
                lib_page.goto(origin + "/dashboard")
                expect(lib_page.locator(".job")).to_have_count(1)
                expect(lib_page.get_by_role("link", name="Đọc EPUB", exact=True)).to_have_count(0)
                expect(lib_page.get_by_role("link", name="Chỉnh sửa sách", exact=True)).to_be_visible()
                expect(lib_page.locator(".job")).to_contain_text("EPUB chưa được xuất lại từ bản chỉnh sửa")
                lib_page.set_viewport_size({"width": 390, "height": 844})
                self.assertTrue(lib_page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

                self.mutate("/chapters/" + added["chapter_id"], {"revision": added["revision"],
                    "content_html": "<p>Đã bổ sung nội dung chương mới</p>"}, "put")

                reader_page.evaluate("window.dispatchEvent(new Event('focus'))")
                expect(reader_page.frame_locator("#frame").locator("body")).to_contain_text("Nội dung bản mới")
                expect(reader_page.locator("#chapters")).to_contain_text("Chương rỗng")
                new_value = reader_page.locator("#chapters option", has_text="Chương rỗng").get_attribute("value")
                reader_page.locator("#chapters").select_option(new_value)
                expect(reader_page.frame_locator("#frame").locator("body")).to_contain_text("Đã bổ sung nội dung chương mới")
                reader_page.set_viewport_size({"width": 390, "height": 844})
                self.assertTrue(reader_page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

                self.assertEqual(errors, [])
                browser.close()
        finally:
            http.shutdown()
            http.server_close()


if __name__ == "__main__":
    unittest.main()
