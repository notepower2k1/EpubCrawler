"""Offline tests for durable EPUB drafts and their exported ZIP contents."""
import base64
import hashlib
import sqlite3
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from book_editor import EditorConflict, EditorError, EditorStore
from epub_reader import spine


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aC1sAAAAASUVORK5CYII=")


def chapter(cid, body="<p>Chương mới</p>", **fields):
    return {"id": cid, "title": cid, "content_html": body, "url": "https://book.test/vn/1", **fields}


class EditorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = EditorStore(self.root / "draft", "book")

    def reopen(self):
        return EditorStore(self.root / "draft", "book")

    def init(self, *rows, **meta):
        self.store.initialize({"title": "Sách", **meta}, list(rows))
        return self.store.overview()["revision"]

    def test_initialize_rollback_persistence_and_paged_summaries(self):
        s = self.store
        self.assertFalse(s.initialized())
        with self.assertRaises(EditorError):
            self.init(chapter("same"), chapter("same"))
        self.assertFalse(self.reopen().initialized())
        rows = [chapter(str(n), title=f"Đọc {n}") for n in range(205)]
        self.init(*rows)
        s = self.reopen()
        self.assertTrue(s.initialized())
        s.initialize({"title": "Khác"}, [])
        self.assertEqual(s.overview()["metadata"]["title"], "Sách")
        self.assertEqual(s.overview()["metadata"]["language"], "vi")
        result = s.chapters(2, "ĐỌC")
        self.assertEqual((result["total"], result["page"], result["page_size"]), (205, 2, 100))
        self.assertEqual([item["id"] for item in result["items"]], ["200", "201", "202", "203", "204"])
        self.assertEqual(set(result["items"][0]), {"id", "title", "excluded", "position", "image_count", "character_count"})
        self.assertEqual(s.chapters(query="%")["total"], 0)
        self.assertEqual(s.chapter("200")["content_html"], rows[200]["content_html"])

    def test_history_order_exclusion_rename_and_branch(self):
        s = self.store
        content = '<div><h1><b>A</b><img src="https://book.test/p.png"/></h1><p>A</p></div>'
        rev = self.init(chapter("A", content), chapter("B"))
        original = s.chapter("A")
        initial = s.overview()["metadata"]
        rev = s.metadata_update({"title": "Truyện", "author": "An"}, rev)["revision"]
        saved = s.chapter_update("A", {"title": "Đổi & <tên>", "excluded": True}, rev)
        rev = saved["revision"]
        self.assertEqual(saved["chapter"], s.chapter("A"))
        renamed = BeautifulSoup(saved["chapter"]["content_html"], "html.parser")
        self.assertEqual(renamed.h1.get_text(), "Đổi & <tên>")
        self.assertEqual(renamed.p.string, "A")
        self.assertTrue(renamed.h1.img)
        result = s.chapter_add("Mới", "<p>Mới</p>", rev, after_id="A")
        cid = result["chapter_id"]
        rev = s.chapter_move("B", "up", result["revision"])["revision"]
        self.assertEqual([c["id"] for c in s.snapshot(rev)["chapters"]], ["B", cid])
        s = self.reopen()
        for _ in range(4):
            new = s.undo(rev)
            self.assertGreater(new["revision"], rev)
            rev = new["revision"]
        self.assertEqual(s.chapter("A"), original)
        self.assertEqual(s.chapters()["total"], 2)
        self.assertEqual(s.overview()["metadata"], initial)
        self.assertFalse(s.overview()["can_undo"])
        for _ in range(4):
            rev = s.redo(rev)["revision"]
        self.assertEqual([c["id"] for c in s.snapshot(rev)["chapters"]], ["B", cid])
        rev = s.undo(rev)["revision"]
        state = s.chapter_update(cid, {"title": "Khác"}, rev)
        self.assertFalse(state["can_redo"])
        with self.assertRaises(EditorError):
            s.redo(state["revision"])

    def test_competing_writes_have_one_winner(self):
        rev = self.init(chapter("A"))
        barrier = Barrier(2)

        def edit(title):
            store = self.reopen()
            barrier.wait(timeout=10)
            try:
                return store.metadata_update({"title": title}, rev)["metadata"]["title"]
            except EditorConflict as error:
                return error.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(edit, ["Một", "Hai"]))
        self.assertCountEqual(outcomes, [409, self.store.overview()["metadata"]["title"]])
        self.assertEqual(self.store.overview()["revision"], rev + 1)

    def test_single_keystroke_journal_size_and_undo(self):
        body = "<p>" + "a" * 50000 + "Z" + "b" * 50000 + "</p>"
        s = self.store
        rev = self.init(chapter("A", body))
        rev = s.chapter_update("A", {"content_html": body.replace("Z", "Đ")}, rev)["revision"]
        with closing(sqlite3.connect(s.path)) as db:
            length = db.execute("SELECT length(changes) FROM history").fetchone()[0]
        self.assertLess(length, 200)
        s.undo(rev)
        self.assertEqual(s.chapter("A")["content_html"], body)

    def test_literal_split_inline_unicode_and_proof_binding(self):
        html = ('<p title="Đào &amp; [1]">Tiếng <a href="https://x.test/Đào">Đ<b>ào &amp;</b>'
                ' [1]</a>! đÀO &amp; [1].</p><img alt="Đào &amp; [1]" src="photo.jpg">')
        s = self.store
        rev = self.init(chapter("A", html), chapter("B", html))
        before = s.chapter("A")
        insert = '<img src=x onerror=bad()> & \\1'
        params = dict(find="Đào & [1]", replace=insert, case_sensitive=False, chapter_ids=["A"], mode="text")
        preview = s.replace_preview(params, rev)
        self.assertEqual((preview["match_count"], preview["chapter_count"]), (2, 1))
        self.assertEqual(preview["samples"][0]["count"], 2)
        self.assertEqual(before, s.chapter("A"))
        token = preview["preview_token"]
        for bad in ({"replace": ""}, {"chapter_ids": None}, {"case_sensitive": True}):
            with self.assertRaises(EditorConflict):
                s.replace_apply({**params, **bad}, rev, token)
        with self.assertRaises(EditorConflict):
            s.replace_apply(params, rev, "sai")
        state = self.reopen().replace_apply(params, rev, token)
        parsed = BeautifulSoup(s.chapter("A")["content_html"], "html.parser")
        self.assertEqual(parsed.p.get_text(), f"Tiếng {insert}! {insert}.")
        self.assertEqual(parsed.p["title"], "Đào & [1]")
        self.assertEqual(parsed.a["href"], "https://x.test/Đào")
        self.assertEqual(parsed.img["alt"], "Đào & [1]")
        self.assertEqual(parsed.img["src"], "https://book.test/vn/photo.jpg")
        self.assertEqual(len(parsed.find_all("img")), 1)
        self.assertEqual(s.chapter("B")["content_html"], before["content_html"])
        with self.assertRaises(EditorConflict):
            s.replace_apply(params, state["revision"], token)
        with self.assertRaises(EditorConflict):
            s.replace_apply(params, rev, token)
        s.undo(state["revision"])
        self.assertEqual(s.chapter("A"), before)

    def test_line_mode_blocks_br_whitespace_and_scope(self):
        body = ("<p>©&nbsp;<b>Mộng</b>  Truyện</p><div>Giữ © Mộng Truyện ở đây.<br>"
                '  © <i>Mộng</i> Truyện <br>Cuối</div><p>© Mộng</p><p>Truyện</p>'
                '<p>© Mộng Truyện<img src="/photo.png"> giữ tiếp.</p>')
        rev = self.init(*(chapter(str(n), body) for n in range(23)))
        params = dict(find=" ©  Mộng Truyện ", replace="", mode="line", chapter_ids=None)
        preview = self.store.replace_preview(params, rev)
        self.assertEqual((preview["match_count"], preview["chapter_count"], len(preview["samples"])), (46, 23, 20))
        self.assertEqual(self.store.replace_preview({**params, "chapter_ids": []}, rev)["match_count"], 0)
        self.store.replace_apply(params, rev, preview["preview_token"])
        parsed = BeautifulSoup(self.store.chapter("0")["content_html"], "html.parser")
        self.assertEqual(parsed.p.get_text().strip(), "")
        self.assertEqual(parsed.div.get_text(strip=True), "Giữ © Mộng Truyện ở đây.Cuối")
        self.assertEqual([p.get_text() for p in parsed.find_all("p")[1:]],
                         ["© Mộng", "Truyện", "© Mộng Truyện giữ tiếp."])

    def test_replacement_limits_and_cross_book_proof(self):
        rev = self.init(chapter("A"))
        for params in (dict(find=""), dict(find="x"*1001), dict(find="x", replace="y"*5001),
                       dict(find=" ", mode="line"), dict(find="x", chapter_ids=["unknown"])):
            with self.assertRaises(EditorError):
                self.store.replace_preview(params, rev)
        other = EditorStore(self.root / "other", "other")
        other.initialize({"title": "B"}, [chapter("A")])
        params = {"find": "mới"}
        with self.assertRaises(EditorConflict):
            other.replace_apply(params, rev, self.store.replace_preview(params, rev)["preview_token"])

    def test_sanitization_at_import_and_update(self):
        bad = ('<base href="https://evil.test"><style>p{display:none}</style><script>bad()</script>'
               '<iframe srcdoc="<script>x</script>"></iframe><svg><script>bad()</script></svg>'
               '<p style="display:none" hidden onclick="bad()">Giữ <b>văn</b> bản.</p>'
               '<a href="jav&#x61;script:bad()">X</a><img src="data:text/html,bad">'
               '<picture><source srcset="//book.test/a.png"><img onerror="bad()" src="bad"></picture>'
               '<!-- hidden --><x-custom is="bad">Đuôi</x-custom>')
        rev = self.init(chapter("A", bad))
        cleaned = self.store.chapter("A")["content_html"]
        parsed = BeautifulSoup(cleaned, "html.parser")
        self.assertEqual(parsed.get_text(), "Giữ văn bản.XĐuôi")
        self.assertEqual(parsed.a.attrs, {})
        self.assertEqual(parsed.p.attrs, {})
        self.assertEqual(parsed.img.attrs, {"src": "https://book.test/a.png"})
        self.assertEqual({tag.name for tag in parsed.find_all(True)}, {"a", "p", "b", "img"})
        saved = self.store.chapter_update("A", {"content_html": bad}, rev)
        self.assertEqual(saved["revision"], rev)
        self.assertEqual(saved["chapter"]["content_html"], cleaned)

    def test_draft_accepts_incomplete_edits_snapshot_validates_included_only(self):
        s = self.store
        rev = self.init(chapter("A", " "), title="")
        with self.assertRaises(EditorError):
            s.snapshot(rev)
        rev = s.metadata_update({"title": "Sách", "language": "en US"}, rev)["revision"]
        with self.assertRaises(EditorError):
            s.snapshot(rev)
        rev = s.metadata_update({"language": "vi-VN"}, rev)["revision"]
        with self.assertRaises(EditorError):
            s.snapshot(rev)
        rev = s.chapter_update("A", {"excluded": True}, rev)["revision"]
        with self.assertRaises(EditorError):
            s.snapshot(rev)
        result = s.chapter_add("", '<img src="https://example.test/a.png">', rev)
        with self.assertRaises(EditorError):
            s.snapshot(result["revision"])
        rev = s.chapter_update(result["chapter_id"], {"title": "Ảnh"}, result["revision"])["revision"]
        self.assertEqual(len(s.snapshot(rev)["chapters"]), 1)

    def test_asset_content_hash_and_signature_validation(self):
        s = self.store
        for data, media in [(PNG, "image/png"), (b"GIF89a123", "image/gif"),
                            (b"\xff\xd8\xff\xe0", "image/jpeg"), (b"RIFF1234WEBP", "image/webp")]:
            result = s.asset_add(data, "../../ignored.svg")
            cid = hashlib.sha256(data).hexdigest()
            self.assertEqual(result, dict(id=cid, url=f"/api/crawl/book/editor/assets/{cid}", media_type=media))
            self.assertEqual(self.reopen().asset(cid), (data, media))
            self.assertEqual(s.asset_add(data, "renamed"), result)
        self.assertFalse(s.initialized())
        for data in (b"<svg/>", b"", PNG + bytes(10 * 1024 * 1024)):
            with self.assertRaises(EditorError):
                s.asset_add(data, "valid.png")
        with self.assertRaises(EditorError):
            s.asset("../book")

    def test_export_snapshot_metadata_safe_headings_cover_assets_and_css(self):
        s = self.store
        cover = s.asset_add(PNG, "cover.png")
        local = s.asset_add(b"GIF89a123", "inside.gif")
        body = (f'<h1>A &amp; B</h1><img src="{local["url"]}"><img src="{cover["url"]}">'
                '<img src="/remote.png"><img src="/remote.png">')
        title = "Mưa <3 & Nắng"
        rev = self.init(chapter("a", body, title="A & B"), chapter("b", "Chữ đầu", title="<em>Tên</em>"),
                        chapter("c", excluded=True), title=title, author="Tác giả", translator="Dịch giả",
                        language="vi-VN", description="Mô tả & đọc", cover=cover["id"])
        snapshot = s.snapshot(rev)
        s.metadata_update({"title": "Sau khi chụp", "cover": None}, rev)
        output = self.root / "edited.epub"
        progress = []
        def prepared(count, total, title):
            self.assertFalse(output.exists())
            progress.append((count, total, title))

        with patch("web_to_epub.download_image_asset", return_value=(PNG, "image/png", ".png")) as download:
            s.export_epub(snapshot, output, on_progress=prepared)
        self.assertEqual(progress, [(1, 2, "A & B"), (2, 2, "<em>Tên</em>")])
        download.assert_called_once_with("https://book.test/remote.png", "https://book.test/vn/1")
        pages = spine(output)["chapters"]
        self.assertEqual([page["path"] for page in pages],
                         ["EPUB/cover.xhtml", "EPUB/nav.xhtml", "EPUB/chapter_1.xhtml", "EPUB/chapter_2.xhtml"])
        with zipfile.ZipFile(output) as archive:
            package = ET.fromstring(archive.read("EPUB/content.opf"))
            metadata = package.find("{*}metadata")
            for key, expected in [("title", title), ("creator", "Tác giả"), ("language", "vi-VN"),
                                  ("description", "Mô tả & đọc"), ("contributor", "Dịch giả")]:
                self.assertEqual(metadata.findtext("{*}"+key), expected)
            self.assertEqual(metadata.findtext("{*}meta[@refines='#translator'][@property='role']"), "trl")
            cover_path = package.find(".//{*}item[@properties='cover-image']").get("href")
            cover_doc = ET.fromstring(archive.read(pages[0]["path"]))
            self.assertEqual(cover_doc.get("lang"), "vi-VN")
            self.assertEqual(cover_doc.findtext(".//{*}title"), "Ảnh bìa")
            guide = package.find("{*}guide/{*}reference[@type='cover']")
            self.assertEqual((guide.get("title"), guide.get("href")), ("Ảnh bìa", "cover.xhtml"))
            self.assertEqual(cover_doc.find(".//{*}img").get("src"), cover_path)
            self.assertEqual(archive.read("EPUB/" + cover_path), PNG)
            first = ET.fromstring(archive.read("EPUB/chapter_1.xhtml"))
            self.assertEqual([h.text for h in first.findall(".//{*}h1")], ["A & B"])
            imgs = [img.get("src") for img in first.findall(".//{*}img")]
            self.assertEqual(imgs[1], cover_path)
            self.assertEqual(imgs[2], imgs[3])
            self.assertEqual([archive.read("EPUB/" + path) for path in imgs], [b"GIF89a123", PNG, PNG, PNG])
            second = ET.fromstring(archive.read("EPUB/chapter_2.xhtml"))
            self.assertEqual(second.findtext(".//{*}h1"), "<em>Tên</em>")
            self.assertIn("Chữ đầu", "".join(second.itertext()))
            self.assertNotIn("EPUB/chapter_3.xhtml", archive.namelist())
            for doc in (first, second):
                href = doc.find(".//{*}link[@rel='stylesheet']").get("href")
                css = archive.read("EPUB/" + href)
                for prop in (b"Noto Sans", b"line-height: 1.8", b"max-width: 100%", b"height: auto"):
                    self.assertIn(prop, css)
        original = output.read_bytes()
        with self.assertRaises(EditorError):
            s.export_epub(snapshot, output)
        self.assertEqual(output.read_bytes(), original)

    def test_export_failure_and_concurrent_destination_creation(self):
        rev = self.init(chapter("A", '<img src="/photo.png">'))
        snapshot = self.store.snapshot(rev)
        output = self.root / "export.epub"
        with patch("web_to_epub.download_image_asset", return_value=None), self.assertRaises(EditorError):
            self.store.export_epub(snapshot, output)
        self.assertFalse(output.exists())
        self.assertEqual(self.store.snapshot(rev), snapshot)

        def download(url, referer):
            output.write_bytes(b"already published")
            return PNG, "image/png", ".png"

        with patch("web_to_epub.download_image_asset", side_effect=download), self.assertRaises(EditorError):
            self.store.export_epub(snapshot, output)
        self.assertEqual(output.read_bytes(), b"already published")


if __name__ == "__main__":
    unittest.main()
