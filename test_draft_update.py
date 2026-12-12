"""Offline tests for carrying a draft into an updated EPUB download."""
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from book_editor import EditorStore, export_updated_draft
from test_book_editor import PNG


class DraftUpdateTests(unittest.TestCase):
    def test_preserves_draft_and_exports_appended_chapters(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "updated.epub"
            root = Path(directory) / "edits"
            source = EditorStore(root / "old", "old")
            image = source.asset_add(PNG, "illustration.png")
            first, second, third = [f"https://book.test/{i}" for i in range(1, 4)]
            source.initialize({"title": "Edited book", "cover": image["id"]}, [
                dict(id="one", title="Original chapter", url=first, content_html="<p>Raw prose</p>"),
                dict(id="two", title="Hidden chapter", url=second, content_html="<p>Hidden prose</p>"),
            ])
            source.chapter_update("one", {
                "title": "Edited chapter",
                "content_html": f'<p>Edited prose</p><img src="https://editor.test{image["url"]}">',
            }, 0)
            source.chapter_update("two", {"excluded": True}, 1)
            manual = source.chapter_add("Manual chapter", "<p>Manual prose</p>", 2)["chapter_id"]
            source.chapter_move(manual, "up", 3)
            source.chapter_move(manual, "up", 4)
            before = source.overview()
            original = source.chapter("one")

            metadata = export_updated_draft(root, "old", "new", [
                ("Raw chapter", "<p>Raw prose</p>", first),
                ("Raw hidden", "<p>Hidden prose</p>", second),
                ("New chapter", "<p>New prose</p>", third),
                ("Duplicate chapter", "<p>Duplicate prose</p>", third),
            ], output)

            target = EditorStore(root / "new", "new")
            self.assertEqual(metadata, before["metadata"])
            self.assertEqual(target.overview()["metadata"], metadata)
            rows = target.chapters()["items"]
            self.assertEqual([row["title"] for row in rows],
                             ["Manual chapter", "Edited chapter", "Hidden chapter", "New chapter"])
            self.assertTrue(target.chapter("two")["excluded"])
            self.assertIn(target.asset_prefix + image["id"], target.chapter("one")["content_html"])
            self.assertEqual(target.asset(image["id"]), (PNG, "image/png"))
            self.assertEqual(source.overview(), before)
            self.assertEqual(source.chapter("one"), original)

            with ZipFile(output) as archive:
                self.assertIn(b"Manual prose", archive.read("EPUB/chapter_1.xhtml"))
                edited = archive.read("EPUB/chapter_2.xhtml")
                self.assertIn(b"Edited prose", edited)
                self.assertNotIn(b"Raw prose", edited)
                image_path = f'images/{image["id"]}.png'
                self.assertIn(f'src="{image_path}"'.encode(), edited)
                self.assertEqual(archive.read(f"EPUB/{image_path}"), PNG)
                self.assertIn(b"New prose", archive.read("EPUB/chapter_3.xhtml"))
                self.assertNotIn("EPUB/chapter_4.xhtml", archive.namelist())

    def test_missing_or_uninitialized_source_creates_no_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "updated.epub"
            self.assertIsNone(export_updated_draft(root, "old", "new", [], output))
            self.assertFalse((root / "old").exists())
            EditorStore(root / "old", "old")
            self.assertIsNone(export_updated_draft(root, "old", "new", [], output))
            self.assertFalse((root / "new").exists())
            self.assertFalse(output.exists())
