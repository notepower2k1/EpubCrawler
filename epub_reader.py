"""Read the exported EPUB itself, without extracting ZIP paths onto disk."""
import mimetypes
import hashlib
from functools import lru_cache
import posixpath
import zipfile
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup


def member(book, name):
    info = book.getinfo(name)
    if info.file_size > 20 * 1024 * 1024:
        raise ValueError("Thành phần EPUB quá lớn để đọc trong trình duyệt.")
    return book.read(info)


def cache_key(path):
    stat = path.stat()
    return path, stat.st_mtime_ns, stat.st_size


def spine(path):
    from pathlib import Path
    return _spine(*cache_key(Path(path)))


@lru_cache(maxsize=12)
def _spine(path, modified, size):
    with zipfile.ZipFile(path) as book:
        container = ET.fromstring(member(book, "META-INF/container.xml"))
        rootfile = container.find(".//{*}rootfile")
        if rootfile is None:
            raise ValueError("EPUB thiếu thông tin sách.")
        opf_path = rootfile.attrib["full-path"]
        package = ET.fromstring(member(book, opf_path))
        base = posixpath.dirname(opf_path)
        manifest = {}
        for item in package.findall(".//{*}manifest/{*}item"):
            manifest[item.attrib["id"]] = {
                "path": posixpath.normpath(posixpath.join(base, unquote(item.attrib["href"]))),
                "type": item.attrib.get("media-type", ""),
            }
        labels = {}
        for ref in package.findall(".//{*}guide/{*}reference"):
            if "cover" in ref.attrib.get("type", "").split():
                target = posixpath.normpath(posixpath.join(base, unquote(ref.attrib.get("href", "").split("#")[0])))
                labels[target] = ref.attrib.get("title") or "Ảnh bìa"
        for item in manifest.values():
            if item["type"] == "application/x-dtbncx+xml":
                toc = ET.fromstring(member(book, item["path"]))
                for point in toc.findall(".//{*}navPoint"):
                    source = point.find("{*}content")
                    label = point.find("{*}navLabel/{*}text")
                    if source is not None and label is not None:
                        target = posixpath.normpath(posixpath.join(
                            posixpath.dirname(item["path"]), unquote(source.attrib["src"].split("#")[0])))
                        labels[target] = label.text or ""
        chapters = []
        for ref in package.findall(".//{*}spine/{*}itemref"):
            item = manifest.get(ref.attrib.get("idref"))
            if item and item["type"] in {"application/xhtml+xml", "text/html"}:
                chapters.append({**item, "title": labels.get(item["path"]) or f"Mục {len(chapters) + 1}"})
        title = package.find(".//{*}metadata/{*}title")
        return {"title": title.text if title is not None else "Sách EPUB", "chapters": chapters}


def epub_quality(path):
    return _quality(*cache_key(path))


@lru_cache(maxsize=8)
def _quality(path, modified, size):
    rows = []
    fingerprints = set()
    with zipfile.ZipFile(path) as book:
        for index, section in enumerate(spine(path)["chapters"]):
            name = section["path"]
            row = dict(index=index, name=section["title"], title=section["title"], url="", status="success")
            flags = []
            try:
                soup = BeautifulSoup(member(book, name), "xml" if section["type"].endswith("+xml") else "lxml")
                body = soup.body or soup
                text = " ".join(body.stripped_strings)
                images = body.find_all("img")
                if images:
                    flags.append("has-images")
                if len(text) < 200 and not images:
                    flags.append("short-content")
                for image in images:
                    src = urlsplit(image.get("src", ""))
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(src.path)))
                    if src.scheme or src.netloc or target not in book.NameToInfo:
                        flags.append("missing-image")
                        break
                if len(text) >= 200:
                    fingerprint = hashlib.sha256(text.encode()).digest()
                    if fingerprint in fingerprints:
                        flags.append("duplicate-content")
                    fingerprints.add(fingerprint)
                row.update(character_count=len(text), image_count=len(images))
            except (KeyError, OSError, ValueError, zipfile.BadZipFile):
                row.update(status="skipped", error="Không đọc được mục này trong EPUB.")
                flags.append("skipped")
            rows.append(dict(row, flags=flags, needs_review=bool(flags)))
    return rows


def chapter_html(path, index, resource_prefix):
    data = spine(path)
    if index < 0 or index >= len(data["chapters"]):
        raise ValueError("Không tìm thấy mục trong EPUB.")
    item = data["chapters"][index]
    with zipfile.ZipFile(path) as book:
        soup = BeautifulSoup(member(book, item["path"]), "xml" if item["type"] == "application/xhtml+xml" else "lxml")
    for node in soup.select("script, iframe, object, embed, form, input, button, base, link, style, meta"):
        node.decompose()
    for node in soup.find_all(True):
        for key in list(node.attrs):
            if key.lower().startswith("on") or key in {"srcdoc", "style", "srcset"}:
                del node[key]
        if node.name == "img":
            src = urlsplit(node.get("src", ""))
            if src.scheme or src.netloc:
                node.decompose()
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(item["path"]), unquote(src.path)))
            node["src"] = resource_prefix + quote(target, safe="/")
        if node.name == "a":
            node.attrs.pop("href", None)
    return {"title": item["title"], "content_html": str(soup.body or soup)}


def image_asset(path, name):
    name = posixpath.normpath(name)
    if name.startswith(("/", "../")) or "\\" in name:
        raise ValueError("Đường dẫn ảnh không hợp lệ.")
    media = mimetypes.guess_type(name)[0] or ""
    if media not in {"image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml"}:
        raise ValueError("Định dạng ảnh chưa hỗ trợ.")
    with zipfile.ZipFile(path) as book:
        return member(book, name), media
