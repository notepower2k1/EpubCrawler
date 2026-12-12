"""HTTP bridge for durable book drafts. Crawled checkpoints are never edited."""
import posixpath
import json
import re
import threading
import uuid
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from ebooklib import epub
from flask import abort, jsonify, request, send_file

from book_editor import EditorError, EditorConflict, EditorStore

MISSING_IMAGE = "Ảnh chưa nhập được — hãy thay ảnh hoặc xóa dòng này"


def register_editor(app, state):
    # Look up paths/state at request time, including in isolated backend tests.
    def store_for(job_id, initialize=True):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", job_id) or job_id not in state["jobs"]:
            abort(404)
        store = EditorStore(state["CHECKPOINT_DIR"].parent / "edits" / job_id, job_id)
        if initialize and not store.initialized():
            job = state["jobs"][job_id]
            if job.get("status") in {"queued", "running", "cancelling", "exporting"}:
                raise EditorConflict("Hãy đợi lượt tải hoàn tất hoặc dừng tải trước khi bắt đầu chỉnh sách.")
            metadata = {
                "title": job.get("config", {}).get("book_title") or "Truyện chưa đặt tên",
                "author": job.get("config", {}).get("author", ""), "translator": "", "language": "vi", "description": "", "cover": None,
            }
            chapters = []
            missing = []
            source_items = state["checkpoint_items"](job_id)
            notices = []
            for item in source_items:
                if item.get("status") != "success":
                    continue
                path = state["CHECKPOINT_DIR"] / job_id / f"{item['index']:06d}.html"
                if not path.is_file():
                    missing.append(item)
                    continue
                chapters.append({
                    "id": f"c{item['index']:06d}", "title": item.get("name") or item.get("title") or f"Chương {item['index'] + 1}",
                    "content_html": path.read_text(encoding="utf-8"), "url": item.get("url", ""), "excluded": False,
                })
            # An existing EPUB supplies metadata/embedded images even if checkpoints also exist.
            output = Path(job.get("output", ""))
            if output.suffix.lower() == ".epub" and output.is_file() and output.resolve().parent == state["OUTPUT_DIR"].resolve():
                try:
                    imported_metadata, imported_chapters, notices = import_epub(output, store)
                except Exception as exc:
                    if not chapters:
                        raise EditorError("Không đọc được EPUB này. Bản gốc vẫn được giữ; hãy thử xuất lại sách từ chương đã lưu.") from exc
                else:
                    metadata.update(imported_metadata)
                    if not chapters and not missing:
                        chapters = imported_chapters
                    else:
                        by_title = {}
                        for imported in imported_chapters:
                            by_title.setdefault(imported["title"].strip(), []).append(imported)
                        # Checkpoint prose stays authoritative. Reuse only corresponding
                        # embedded images, and only when the export is at least as recent.
                        for checkpoint in chapters:
                            candidates = by_title.get(checkpoint["title"].strip(), [])
                            if len(candidates) != 1:
                                continue
                            index = int(checkpoint["id"][1:])
                            checkpoint_path = state["CHECKPOINT_DIR"] / job_id / f"{index:06d}.html"
                            if output.stat().st_mtime_ns >= checkpoint_path.stat().st_mtime_ns:
                                checkpoint["content_html"] = reuse_embedded_images(checkpoint["content_html"], candidates[0]["content_html"])
                        for item in list(missing):
                            title = item.get("name") or item.get("title") or f"Chương {item['index'] + 1}"
                            candidates = by_title.get(title.strip(), [])
                            if len(candidates) == 1:
                                chapters.append({**candidates[0], "id": f"c{item['index']:06d}", "title": title, "url": item.get("url", "")})
                                missing.remove(item)
                        chapters.sort(key=lambda item: item["id"])
            if missing:
                names = ", ".join(item.get("name") or str(item["index"] + 1) for item in missing[:5])
                raise EditorError(f"Thiếu nội dung checkpoint của {len(missing)} chương ({names}). Hãy tải lại những chương này trước khi tạo bản nháp; bản gốc vẫn được giữ.")
            if not chapters:
                raise EditorError("Chưa có nội dung để chỉnh sửa. Hãy tải ít nhất một chương hoặc xuất EPUB trước.")
            store.initialize(metadata, chapters)
            state["_atomic_write"](store.directory / "import-notices.json", json.dumps(notices, ensure_ascii=False))
        return store

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise EditorError("Dữ liệu chỉnh sửa không hợp lệ.")
        return data

    def revision(data):
        value = data.get("revision")
        if type(value) is not int or value < 0:
            raise EditorError("Thiếu phiên bản bản nháp. Hãy mở lại trang chỉnh sách.")
        return value

    @app.errorhandler(EditorError)
    def editor_error(error):
        return jsonify({"error": str(error)}), getattr(error, "status", 400)

    @app.route("/editor/<job_id>")
    def book_editor_page(job_id):
        if job_id not in state["jobs"]:
            abort(404)
        return send_file(state["BASE_DIR"] / "editor.html")

    @app.route("/editor-static/<name>")
    def book_editor_static(name):
        if name not in {"editor.js", "editor.css"}:
            abort(404)
        return send_file(state["BASE_DIR"] / name)

    @app.route("/api/crawl/<job_id>/editor")
    def book_editor_overview(job_id):
        store = store_for(job_id)
        data = store.overview()
        notices = store.directory / "import-notices.json"
        if notices.is_file():
            data["warnings"] = json.loads(notices.read_text(encoding="utf-8"))
        return jsonify(data)

    @app.route("/api/crawl/<job_id>/editor/metadata", methods=["PUT"])
    def book_editor_metadata(job_id):
        data = body()
        if not isinstance(data.get("metadata"), dict):
            raise EditorError("Thông tin sách không hợp lệ.")
        return jsonify(store_for(job_id).metadata_update(data["metadata"], revision(data)))

    @app.route("/api/crawl/<job_id>/editor/chapters", methods=["GET", "POST"])
    def book_editor_chapters(job_id):
        store = store_for(job_id)
        if request.method == "GET":
            try:
                page = int(request.args.get("page", 0))
                if page < 0:
                    raise ValueError()
            except ValueError:
                raise EditorError("Số trang không hợp lệ.")
            return jsonify(store.chapters(page, request.args.get("q", "")))
        data = body()
        return jsonify(store.chapter_add(data.get("title", "Chương mới"), data.get("content_html", "<p></p>"),
                                         revision(data), data.get("after_id")))

    @app.route("/api/crawl/<job_id>/editor/chapters/<chapter_id>", methods=["GET", "PUT"])
    def book_editor_chapter(job_id, chapter_id):
        store = store_for(job_id)
        if request.method == "GET":
            return jsonify(store.chapter(chapter_id))
        data = body()
        changes = {key: data[key] for key in ("title", "content_html", "excluded") if key in data}
        return jsonify(store.chapter_update(chapter_id, changes, revision(data)))

    @app.route("/api/crawl/<job_id>/editor/chapters/<chapter_id>/move", methods=["POST"])
    def book_editor_move(job_id, chapter_id):
        data = body()
        return jsonify(store_for(job_id).chapter_move(chapter_id, data.get("direction"), revision(data)))

    @app.route("/api/crawl/<job_id>/editor/undo", methods=["POST"])
    def book_editor_undo(job_id):
        data = body()
        return jsonify(store_for(job_id).undo(revision(data)))

    @app.route("/api/crawl/<job_id>/editor/redo", methods=["POST"])
    def book_editor_redo(job_id):
        data = body()
        return jsonify(store_for(job_id).redo(revision(data)))

    @app.route("/api/crawl/<job_id>/editor/assets", methods=["POST"])
    def book_editor_upload(job_id):
        store = store_for(job_id)
        upload = request.files.get("file")
        if upload is None:
            raise EditorError("Hãy chọn một ảnh để tải lên.")
        content = upload.stream.read(10 * 1024 * 1024 + 1)
        return jsonify(store.asset_add(content, upload.filename or "image"))

    @app.route("/api/crawl/<job_id>/editor/assets/<asset_id>")
    def book_editor_asset(job_id, asset_id):
        data, media_type = store_for(job_id, initialize=False).asset(asset_id)
        response = send_file(BytesIO(data), mimetype=media_type, max_age=31536000)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.route("/api/crawl/<job_id>/editor/replace/preview", methods=["POST"])
    def book_editor_replace_preview(job_id):
        data = body()
        return jsonify(store_for(job_id).replace_preview(data, revision(data)))

    @app.route("/api/crawl/<job_id>/editor/replace/apply", methods=["POST"])
    def book_editor_replace_apply(job_id):
        data = body()
        return jsonify(store_for(job_id).replace_apply(data, revision(data), data.get("preview_token", "")))

    @app.route("/api/crawl/<job_id>/editor/export", methods=["POST"])
    def book_editor_export(job_id):
        data = body()
        store = store_for(job_id)
        snapshot = store.snapshot(revision(data))
        for chapter in snapshot["chapters"]:
            soup = BeautifulSoup(chapter["content_html"], "lxml")
            if any(node.get_text(strip=True) for node in soup.find_all(title=MISSING_IMAGE)):
                raise EditorError(f"Chương «{chapter['title']}» có ảnh chưa nhập được. Hãy thay ảnh hoặc xóa dòng thông báo trong chương rồi xuất lại.")
        source = state["jobs"][job_id]
        export_id = uuid.uuid4().hex[:12]
        while export_id in state["jobs"] or (state["OUTPUT_DIR"] / f"{export_id}.epub").exists():
            export_id = uuid.uuid4().hex[:12]
        output = state["OUTPUT_DIR"] / f"{export_id}.epub"
        config = {**source.get("config", {}), "book_title": snapshot["metadata"]["title"]}
        # Keep the original story grouping, including drafts made from a sample chapter.
        config["source_url"] = config.get("source_url") or config.get("url", "")
        job = {
            "status": "exporting", "format": "epub", "output": str(output), "config": config,
            "total": len(snapshot["chapters"]), "completed": 0, "progress": 0, "skipped": 0,
            "test_only": False, "source_job_id": job_id, "edited_revision": revision(data),
            "created_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
            "current": "Đang tạo EPUB từ bản chỉnh sửa…", "retry_queue": [],
        }
        state["jobs"][export_id] = job
        state["append_job_log"](export_id, f"START edited-export source_job={job_id} revision={revision(data)}")

        def progress(completed, total, title):
            job.update(progress=completed, current=f"Đang chuẩn bị chương {completed} / {total}: {title}")
            if completed % 25 == 0 or completed == total:
                state["append_job_log"](export_id, f"EXPORT [{completed}/{total}] {title}")

        def export():
            try:
                store.export_epub(snapshot, output, on_progress=progress)
                job.update(status="done", completed=job["total"], progress=job["total"], current="")
                state["append_job_log"](export_id, "DONE edited-export (original retained)")
            except Exception as exc:
                job.update(status=f"error: {exc}", current="Không xuất được EPUB; bản nháp và bản gốc vẫn được giữ.")
                state["append_job_log"](export_id, f"ERROR edited-export {exc}")

        threading.Thread(target=export, daemon=True).start()
        return jsonify({"job_id": export_id, "status": "exporting"}), 202


def import_epub(path, store):
    """Read a local export, preserving embedded image bytes without HTTP downloads."""
    book = epub.read_epub(str(path), options={"ignore_ncx": False})
    metadata = {}
    notices = []
    for field, key in (("title", "title"), ("language", "language"), ("description", "description")):
        values = book.get_metadata("DC", key)
        if values and values[0][0]:
            metadata[field] = values[0][0]
    authors = [value for value, _ in book.get_metadata("DC", "creator") if value]
    if authors:
        metadata["author"] = ", ".join(authors)
    translators = [value for value, attrs in book.get_metadata("DC", "contributor")
                   if value and any(key.endswith("role") and role == "trl" for key, role in attrs.items())]
    if translators:
        metadata["translator"] = ", ".join(translators)
    assets = {}

    def asset_for(item):
        if item.file_name not in assets:
            assets[item.file_name] = store.asset_add(item.get_content(), Path(item.file_name).name)
        return assets[item.file_name]

    covers = book.get_metadata("OPF", "cover")
    cover = book.get_item_with_id(covers[0][1].get("content")) if covers else None
    if cover is None:
        cover = next((item for item in book.get_items() if isinstance(item, epub.EpubCover)), None)
    if cover is not None:
        try:
            metadata["cover"] = asset_for(cover)["id"]
        except EditorError:
            notices.append("Ảnh bìa gốc không thuộc định dạng hoặc dung lượng được hỗ trợ. Hãy chọn ảnh bìa mới nếu cần.")
    toc_titles = {}

    def read_toc(items):
        for item in items:
            if isinstance(item, tuple):
                read_toc([item[0]])
                read_toc(item[1])
            elif getattr(item, "href", None):
                toc_titles[unquote(item.href.split("#", 1)[0])] = item.title
    read_toc(book.toc)
    cover_pages = {unquote(item.get("href", "").split("#", 1)[0]) for item in book.guide
                   if "cover" in item.get("type", "").split()}
    chapters = []
    for item_id, _linear in book.spine:
        item = book.get_item_with_id(item_id)
        if not isinstance(item, epub.EpubHtml) or isinstance(item, (epub.EpubNav, epub.EpubCoverHtml)):
            continue
        if item.file_name in cover_pages:
            continue
        soup = BeautifulSoup(item.content, "xml" if item.media_type == "application/xhtml+xml" else "lxml")
        heading = soup.find(re.compile(r"^h[1-6]$"))
        title = toc_titles.get(item.file_name) or (heading.get_text(" ", strip=True) if heading else "") or item.title or f"Chương {len(chapters) + 1}"
        for image in soup.find_all("img"):
            src = urlsplit(image.get("src", ""))
            if src.scheme or src.netloc:
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(item.file_name), unquote(src.path)))
            asset = book.get_item_with_href(target)
            if asset is not None:
                try:
                    image["src"] = asset_for(asset)["url"]
                except EditorError:
                    message = f"{MISSING_IMAGE}: {Path(target).name}."
                    marker = soup.new_tag("p", title=MISSING_IMAGE)
                    marker.string = message
                    image.replace_with(marker)
                    notices.append(f"Chương «{title}»: không nhập được ảnh {Path(target).name}. Hãy thay ảnh hoặc xóa dòng thông báo trong chương.")
            else:
                marker = soup.new_tag("p", title=MISSING_IMAGE)
                marker.string = f"{MISSING_IMAGE}: {Path(target).name}."
                image.replace_with(marker)
                notices.append(f"Chương «{title}»: EPUB thiếu tệp ảnh {Path(target).name}.")
        chapters.append({"id": f"e{len(chapters):06d}", "title": title,
                         "content_html": str(soup.body or soup), "url": "", "excluded": False})
    return metadata, chapters, notices


def reuse_embedded_images(checkpoint_html, epub_html):
    """Keep exact checkpoint prose; copy image URLs only when chapter content agrees."""
    checkpoint = BeautifulSoup(checkpoint_html, "lxml")
    exported = BeautifulSoup(epub_html, "lxml")
    # Exported headings can be added by the EPUB writer and are not chapter prose.
    def prose(soup):
        clone = BeautifulSoup(str(soup), "lxml")
        for heading in clone.find_all(re.compile(r"^h[1-6]$")):
            heading.decompose()
        for ignored in clone.select("script,style"):
            ignored.decompose()
        return " ".join(clone.get_text(" ", strip=True).split())
    original_images, embedded_images = checkpoint.find_all("img"), exported.find_all("img")
    if not original_images or prose(checkpoint) != prose(exported) or len(original_images) != len(embedded_images):
        return checkpoint_html
    for original, embedded in zip(original_images, embedded_images):
        if "/editor/assets/" in embedded.get("src", ""):
            original["src"] = embedded["src"]
            for attr in ("srcset", "data-src", "data-original", "data-lazy-src", "data-url", "data-srcset"):
                original.attrs.pop(attr, None)
    return str(checkpoint.body or checkpoint)
