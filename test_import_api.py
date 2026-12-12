import base64
import io
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from epub_reader import spine
from import_api import register_import
from job_store import JobStore


COVER = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aFioAAAAASUVORK5CYII="
)
CHAPTER = '<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"><body>Xin chào</body></html>'


def make_epub(cover="epub3", *, chapter=CHAPTER, href="chapter.xhtml", extra=None):
    cover_item = ""
    cover_meta = ""
    if cover:
        properties = ' properties="cover-image"' if cover == "epub3" else ""
        cover_item = f'<item id="image" href="b%C3%ACa.png" media-type="image/png"{properties}/>'
        if cover == "epub2":
            cover_meta = '<meta name="cover" content="image"/>'
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", '<container><rootfiles>'
                      '<rootfile full-path="OPS/book.opf"/></rootfiles></container>')
        book.writestr("OPS/book.opf", f'<package xmlns:dc="http://purl.org/dc/elements/1.1/">'
                      f'<metadata><dc:title>Tiếng Việt</dc:title><dc:creator>Tác giả</dc:creator>'
                      f'{cover_meta}</metadata><manifest>'
                      f'<item id="chapter" href="{href}" media-type="application/xhtml+xml"/>'
                      f'{cover_item}</manifest><spine><itemref idref="chapter"/></spine></package>')
        book.writestr("OPS/chapter.xhtml", chapter)
        if cover:
            book.writestr("OPS/bìa.png", COVER)
        if extra:
            book.writestr(*extra)
    stream.seek(0)
    return stream


class ImportApiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.output = root / "output"
        self.output.mkdir()
        self.history = JobStore(root / "history.sqlite3")
        self.jobs = {}
        self.state = {"OUTPUT_DIR": self.output, "jobs": self.jobs,
                      "persist_job": lambda job_id: self.history.save(job_id, self.jobs[job_id])}
        self.client = self.make_client()

    def make_client(self):
        app = Flask(__name__)
        register_import(app, self.state)
        return app.test_client()

    def upload(self, stream, filename="sách.epub"):
        return self.client.post("/api/books/import", data={"file": (stream, filename)})

    def assert_rejected(self, response, status, message):
        self.assertEqual(response.status_code, status)
        self.assertIn(message, response.json["error"])
        self.assertEqual(self.jobs, {})
        self.assertEqual(self.history.load(), {})
        self.assertEqual(list(self.output.iterdir()), [])

    def test_import_persists_original_and_serves_both_cover_declarations(self):
        for version in ("epub2", "epub3"):
            with self.subTest(version=version):
                stream = make_epub(version)
                original = stream.getvalue()
                result = self.upload(stream, "../sách.EPUB")
                self.assertEqual(result.status_code, 200)
                job_id = result.json["job_id"]
                self.assertEqual(result.json, {"job_id": job_id})
                job = self.history.load()[job_id]["job"]
                self.assertEqual(job, self.jobs[job_id])
                self.assertEqual(job["config"], {"book_title": "Tiếng Việt", "author": "Tác giả"})
                self.assertEqual((job["status"], job["total"], job["completed"]), ("done", 1, 1))
                path = self.output / f"{job_id}.epub"
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(len(spine(path)["chapters"]), 1)
                restored = {key: value["job"] for key, value in self.history.load().items()}
                self.state["jobs"] = restored
                with self.make_client().get(f"/api/crawl/{job_id}/cover") as cover:
                    self.assertEqual(cover.status_code, 200)
                    self.assertEqual(cover.data, COVER)
                    self.assertEqual(cover.mimetype, "image/png")
                    self.assertEqual(cover.headers["X-Content-Type-Options"], "nosniff")
                self.state["jobs"] = self.jobs

    def test_missing_cover_or_job_returns_404(self):
        job_id = self.upload(make_epub(None)).json["job_id"]
        for key in (job_id, "missing"):
            self.assertEqual(self.client.get(f"/api/crawl/{key}/cover").status_code, 404)
        self.jobs[job_id]["output"] = str(self.output / "missing.epub")
        self.assertEqual(self.client.get(f"/api/crawl/{job_id}/cover").status_code, 404)

    def test_missing_field_wrong_extension_and_invalid_zip(self):
        self.assert_rejected(self.client.post("/api/books/import"), 400, "Hãy chọn")
        self.assert_rejected(self.upload(make_epub(), "sách.zip"), 400, "đuôi .epub")
        self.assert_rejected(self.upload(io.BytesIO(b"invalid")), 400, "Không đọc được EPUB")

    def test_archive_limits(self):
        for setting, limit, status, message in (
            ("MAX_UPLOAD", 100, 413, "giới hạn tải lên"),
            ("MAX_ENTRIES", 2, 400, "quá nhiều tệp"),
            ("MAX_EXPANDED", 100, 400, "giải nén quá lớn"),
            ("MAX_MEMBER", 30, 400, "giới hạn dung lượng"),
            ("MAX_XML", 50, 400, "XML"),
        ):
            with self.subTest(setting=setting), patch(f"import_api.{setting}", limit):
                self.assert_rejected(self.upload(make_epub()), status, message)

    def test_unsafe_zip_entries_and_manifest_paths(self):
        for path in ("../outside", "/absolute", "C:/absolute", "ops/CHAPTER.xhtml"):
            with self.subTest(path=path):
                self.assert_rejected(self.upload(make_epub(extra=(path, b"bad"))), 400, "đường dẫn")
        # zipfile normalizes backslashes on Windows when creating an archive.
        raw = make_epub(extra=("folder/escape", b"bad")).getvalue()
        self.assert_rejected(self.upload(io.BytesIO(raw.replace(b"folder/escape", b"folder\\escape"))),
                             400, "đường dẫn")
        symlink = zipfile.ZipInfo("link")
        symlink.create_system = 3
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.assert_rejected(self.upload(make_epub(extra=(symlink, b"target"))), 400, "liên kết")
        for href in ("%2e%2e/%2e%2e/outside", "https://example.invalid/chapter.xhtml"):
            self.assert_rejected(self.upload(make_epub(href=href)), 400, "đường dẫn")

    def test_malformed_and_unsafe_xml(self):
        self.assert_rejected(self.upload(make_epub(chapter="<html>")), 400, "Không đọc được EPUB")
        dtd = '<!DOCTYPE html [<!ENTITY secret SYSTEM "file:///secret">]><html>&secret;</html>'
        self.assert_rejected(self.upload(make_epub(chapter=dtd.encode("utf-16"))), 400, "XML không an toàn")

    def test_corrupt_unreferenced_member(self):
        source = make_epub(extra=("unused.bin", b"before_crc_check")).getvalue()
        corrupted = source.replace(b"before_crc_check", b"failed_crc_check")
        self.assertEqual(len(source), len(corrupted))
        self.assert_rejected(self.upload(io.BytesIO(corrupted)), 400, "Không đọc được EPUB")

    def test_storage_failure_rolls_back(self):
        with patch.dict(self.state, persist_job=unittest.mock.Mock(side_effect=OSError("offline"))):
            with self.assertLogs("test_import_api", level="ERROR"):
                response = self.upload(make_epub())
        self.assert_rejected(response, 500, "Không thể lưu")


if __name__ == "__main__":
    unittest.main()
