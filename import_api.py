"""Import an EPUB as a completed library job and serve its embedded cover."""

import posixpath
import re
import stat
import uuid
import zipfile
import zlib
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from xml.parsers import expat

from flask import abort, jsonify, request, send_file
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge

from book_editor import EditorError
from book_sync import draft_cover


MIB = 1024 * 1024
MAX_UPLOAD = 50 * MIB
MAX_EXPANDED = 200 * MIB
MAX_MEMBER = 20 * MIB
MAX_XML = 8 * MIB
MAX_ENTRIES = 5000
XML_SUFFIXES = {".xml", ".opf", ".ncx", ".xhtml", ".svg", ".smil"}
CHAPTER_TYPES = {"application/xhtml+xml", "text/html"}
ARCHIVE_ERRORS = (ValueError, KeyError, RuntimeError, NotImplementedError,
                  zipfile.BadZipFile, zlib.error, expat.ExpatError, ElementTree.ParseError)
IMAGE_SIGNATURES = {"image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",),
                    "image/gif": (b"GIF87a", b"GIF89a"), "image/webp": (b"RIFF",)}


class InvalidEpub(ValueError):
    pass


def safe_name(name):
    return bool(name) and not re.search(r'[\\:\x00-\x1f]', name) and all(
        part not in {"", ".", ".."} for part in name.split("/")
    )


def check_xml(data):
    if len(data) > MAX_XML:
        raise InvalidEpub("Một tài liệu XML trong EPUB vượt quá giới hạn dung lượng.")

    def reject_dtd(name, system_id, public_id, has_internal_subset):
        if name != "html" or system_id or public_id or has_internal_subset:
            raise InvalidEpub("EPUB chứa khai báo XML không an toàn.")

    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartDoctypeDeclHandler = reject_dtd
    parser.Parse(data, True)


def read_xml(book, name):
    if book.getinfo(name).file_size > MAX_XML:
        raise InvalidEpub("Một tài liệu XML trong EPUB vượt quá giới hạn dung lượng.")
    data = book.read(name)
    check_xml(data)
    return ElementTree.fromstring(data)


def package_manifest(book):
    container = read_xml(book, "META-INF/container.xml")
    rootfile = container.find(".//{*}rootfile")
    opf_path = rootfile.get("full-path", "") if rootfile is not None else ""
    if not safe_name(opf_path):
        raise InvalidEpub("EPUB thiếu đường dẫn hợp lệ đến thông tin sách.")
    package = read_xml(book, opf_path)
    if package.tag.rsplit("}", 1)[-1] != "package":
        raise InvalidEpub("Tệp thông tin sách trong EPUB không hợp lệ.")

    manifest = {}
    base = posixpath.dirname(opf_path)
    for item in package.findall("./{*}manifest/{*}item"):
        item_id = item.attrib["id"]
        href = urlsplit(item.attrib["href"])
        relative = unquote(href.path)
        name = posixpath.normpath(posixpath.join(base, relative))
        if (not item_id or item_id in manifest or not relative or href.scheme or href.netloc
                or href.query or href.fragment or not safe_name(name)
                or re.search(r'[\\:\x00-\x1f]', relative)):
            raise InvalidEpub("EPUB chứa đường dẫn tài nguyên hoặc mã mục không hợp lệ.")
        if book.getinfo(name).is_dir():
            raise InvalidEpub("EPUB tham chiếu tới thư mục thay cho tệp tài nguyên.")
        manifest[item_id] = (name, item.get("media-type", ""), item.get("properties", "").split())
    return package, manifest


def inspect_epub(path, fallback_title):
    with zipfile.ZipFile(path) as book:
        entries = book.infolist()
        if len(entries) > MAX_ENTRIES or sum(info.file_size for info in entries) > MAX_EXPANDED:
            raise InvalidEpub("EPUB có quá nhiều tệp hoặc dung lượng giải nén quá lớn.")
        seen = set()
        xml_members = set()
        for info in entries:
            name = info.orig_filename
            key = name.removesuffix("/") if info.is_dir() else name
            if not safe_name(key) or name != info.filename or key.casefold() in seen:
                raise InvalidEpub("EPUB chứa tên tệp trùng lặp hoặc đường dẫn không an toàn.")
            seen.add(key.casefold())
            if (info.flag_bits & 1 or stat.S_ISLNK(info.external_attr >> 16)
                    or info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}):
                raise InvalidEpub("EPUB chứa tệp mã hóa, liên kết hoặc kiểu nén không hỗ trợ.")
            if info.file_size > MAX_MEMBER:
                raise InvalidEpub("Một tệp trong EPUB vượt quá giới hạn dung lượng.")
            if not info.is_dir() and Path(name).suffix.lower() in XML_SUFFIXES:
                xml_members.add(name)

        if book.getinfo("mimetype").file_size != 20 or book.read("mimetype") != b"application/epub+zip":
            raise InvalidEpub("Tệp tải lên không đúng định dạng EPUB.")
        package, manifest = package_manifest(book)
        xml_members.update(name for name, media, _ in manifest.values()
                           if media.endswith(("+xml", "/xml")))

        # Read every member to verify its CRC and local header before publishing the file.
        for info in entries:
            if info.filename in xml_members:
                if info.file_size > MAX_XML:
                    raise InvalidEpub("Một tài liệu XML trong EPUB vượt quá giới hạn dung lượng.")
                check_xml(book.read(info))
            else:
                with book.open(info) as member:
                    while member.read(MIB):
                        pass

        chapters = 0
        for ref in package.findall("./{*}spine/{*}itemref"):
            _, media, _ = manifest[ref.attrib["idref"]]
            chapters += media in CHAPTER_TYPES
        if not chapters:
            raise InvalidEpub("EPUB không có chương sách có thể đọc được.")
        title = package.findtext("./{*}metadata/{*}title", "").strip()
        authors = [node.text.strip() for node in package.findall("./{*}metadata/{*}creator")
                   if node.text and node.text.strip()]
        return {"book_title": title or fallback_title, "author": ", ".join(authors)}, chapters


def embedded_cover(path):
    with zipfile.ZipFile(path) as book:
        package, manifest = package_manifest(book)
        candidates = [item for item in manifest.values() if "cover-image" in item[2]]
        for meta in package.findall("./{*}metadata/{*}meta"):
            if meta.get("name") == "cover" and meta.get("content") in manifest:
                candidates.append(manifest[meta.get("content")])
        for name, media, _ in candidates:
            limit = MAX_XML if media == "image/svg+xml" else MAX_MEMBER
            if book.getinfo(name).file_size > limit or media not in {*IMAGE_SIGNATURES, "image/svg+xml"}:
                continue
            data = book.read(name)
            if media == "image/svg+xml":
                check_xml(data)
                if ElementTree.fromstring(data).tag == "{http://www.w3.org/2000/svg}svg":
                    return data, media
            elif data.startswith(IMAGE_SIGNATURES[media]) and (media != "image/webp" or data[8:12] == b"WEBP"):
                return data, media
    return None


def register_import(app, state):
    @app.post("/api/books/import")
    def import_book():
        size_error = "Tệp EPUB vượt quá giới hạn tải lên 50 MB."
        try:
            multipart_limit = MAX_UPLOAD + MIB
            # Flask 3.1 supports a request-local limit, including chunked requests.
            limit = getattr(type(request._get_current_object()), "max_content_length", None)
            if getattr(limit, "fset", None) is not None:
                request.max_content_length = min(request.max_content_length or multipart_limit, multipart_limit)
            if request.content_length is not None and request.content_length > multipart_limit:
                raise RequestEntityTooLarge()
            upload = request.files.get("file")
            if upload is None or not upload.filename:
                return jsonify(error="Hãy chọn tệp EPUB để nhập."), 400
            filename = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
            if Path(filename).suffix.lower() != ".epub":
                return jsonify(error="Hãy chọn tệp có đuôi .epub."), 400

            output_dir = state["OUTPUT_DIR"]
            temporary = None
            try:
                with NamedTemporaryFile(dir=output_dir, suffix=".tmp", delete=False) as staged:
                    temporary = Path(staged.name)
                    while chunk := upload.stream.read(MIB):
                        if staged.tell() + len(chunk) > MAX_UPLOAD:
                            raise RequestEntityTooLarge()
                        staged.write(chunk)
                config, chapters = inspect_epub(temporary, Path(filename).stem.strip() or "Sách EPUB")
                job_id = uuid.uuid4().hex
                output = output_dir / f"{job_id}.epub"
                job = {
                    "status": "done", "format": "epub", "output": str(output), "config": config,
                    "total": chapters, "completed": chapters, "progress": chapters, "skipped": 0,
                    "failed": 0, "checkpoint_count": 0, "test_only": False, "current": "", "imported": True,
                    "retry_queue": [], "skipped_chapters": [],
                }
                temporary.rename(output)
                state["jobs"][job_id] = job
                try:
                    state["persist_job"](job_id)
                except Exception:
                    state["jobs"].pop(job_id, None)
                    output.unlink(missing_ok=True)
                    raise
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        except RequestEntityTooLarge:
            return jsonify(error=size_error), 413
        except InvalidEpub as error:
            return jsonify(error=str(error)), 400
        except (BadRequest, *ARCHIVE_ERRORS):
            return jsonify(error="Không đọc được EPUB. Tệp có thể bị hỏng hoặc thiếu nội dung."), 400
        except Exception:
            app.logger.exception("EPUB import failed")
            return jsonify(error="Không thể lưu sách EPUB. Hãy thử lại."), 500
        return jsonify(job_id=job_id)

    @app.get("/api/crawl/<job_id>/cover")
    def book_cover(job_id):
        job = state["jobs"].get(job_id)
        if not job:
            abort(404)
        try:
            has_draft, cover = draft_cover(state, job_id)
        except (OSError, EditorError):
            abort(404)
        if has_draft:
            if cover is None:
                abort(404)
            data, media = cover
            response = send_file(BytesIO(data), mimetype=media, max_age=0)
            response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        if job.get("format") != "epub":
            abort(404)
        path = Path(job.get("output") or "")
        try:
            if path.resolve().parent != state["OUTPUT_DIR"].resolve() or path.suffix.lower() != ".epub":
                abort(404)
            cover = embedded_cover(path)
        except (OSError, *ARCHIVE_ERRORS):
            abort(404)
        if cover is None:
            abort(404)
        data, media = cover
        response = send_file(BytesIO(data), mimetype=media, max_age=3600)
        response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
