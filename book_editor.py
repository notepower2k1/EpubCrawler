"""Persistent, revisioned drafts for one crawl. Source files are never opened."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag
from ebooklib import epub


class EditorError(ValueError):
    status = 400


class EditorConflict(EditorError):
    status = 409


_DEFAULTS = dict(title="", author="", translator="", language="vi", description="", cover=None)
_SUMMARY = "id,title,position,excluded,character_count,image_count"
_FULL = _SUMMARY + ",url,content_html"
_JOIN = "chapters JOIN bodies USING(id)"
_BLOCKS = set("address article aside blockquote caption dd div dl dt figcaption figure footer "
              "h1 h2 h3 h4 h5 h6 header li main ol p pre section table tbody td th thead tr ul".split())
_ALLOWED = _BLOCKS | set("a abbr b br cite code del em hr i img ins kbd mark q rp rt ruby s "
                         "samp small span strong sub sup u var wbr".split())
_DROP = set("base button embed form head iframe input link math meta noscript object plaintext "
            "script select style svg template textarea title xmp".split())
_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
_BAD_XML = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _string(value):
    if not isinstance(value, str) or _BAD_XML.search(value):
        raise EditorError("Vui lòng nhập văn bản chỉ chứa các ký tự hợp lệ trong EPUB.")
    return value


def _boolean(value):
    if type(value) is not bool:
        raise EditorError("Giá trị này phải là bật hoặc tắt.")
    return value


def _fields(value, allowed):
    if not isinstance(value, dict) or value.keys() - set(allowed):
        raise EditorError("Có mục thông tin không hợp lệ hoặc chưa được hỗ trợ.")
    return value


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _remote(value, base=""):
    if not value or "\\" in value or any(ord(c) < 32 for c in value):
        return ""
    try:
        url = urljoin(base, value.strip())
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and parts.hostname:
            return url
    except ValueError:
        pass
    return ""


def _chapter_dict(row):
    if row is None:
        raise EditorError("Không tìm thấy chương này.")
    return {**row, "excluded": bool(row["excluded"])}


def _asset_id(url, prefix):
    if url.startswith(("http://", "https://")):
        url = urlsplit(url).path
    if url.startswith(prefix):
        value = url[len(prefix):]
        if re.fullmatch("[0-9a-f]{64}", value):
            return value
    return None


def _splice(old, new):
    """Keep just the changed window and its offset, in Unicode code points."""
    start = 0
    limit = min(len(old), len(new))
    while start < limit and old[start] == new[start]:
        start += 1
    end = 0
    while end < limit - start and old[-1-end] == new[-1-end]:
        end += 1
    return [start, old[start:len(old)-end], new[start:len(new)-end]]


def _rename_heading(body, old, new):
    """Update an imported leading chapter label while preserving its inline images."""
    soup = BeautifulSoup(body, "html.parser")
    for node in soup.descendants:
        if isinstance(node, Tag) and node.name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            if " ".join(node.get_text().split()) == " ".join(old.split()):
                strings = list(node.strings)
                if strings:
                    strings[0].replace_with(new)
                    for rest in strings[1:]:
                        rest.extract()
                else:
                    node.insert(0, new)
                return soup
            break
        if (isinstance(node, NavigableString) and node.strip()) or getattr(node, "name", "") == "img":
            break
    return None


def _lines(soup):
    """Yield adjacent text nodes across inline markup, bounded by visible breaks."""
    nodes = []
    for node in _walk(soup):
        if type(node) is NavigableString:
            nodes.append(node)
        elif node.name in _BLOCKS or node.name in ("br", "hr"):
            if nodes:
                yield nodes
                nodes = []
    if nodes:
        yield nodes


def _walk(root):
    # Explicit iterators also handle deeply nested imported markup.
    stack = [(root, iter(root.children))]
    while stack:
        parent, children = stack[-1]
        node = next(children, None)
        if node is None:
            stack.pop()
            yield parent
        else:
            yield node
            if isinstance(node, Tag):
                stack.append((node, iter(node.children)))


def _replace_body(body, pattern, replacement, line_mode, apply):
    soup = BeautifulSoup(body, "html.parser")
    count = 0
    sample = None
    for nodes in _lines(soup):
        source = "".join(nodes)
        if line_mode:
            match = pattern.fullmatch(source, len(source) - len(source.lstrip()), len(source.rstrip()))
            matches = [match] if match else []
        else:
            matches = pattern.finditer(source)
        ends = []
        edits = defaultdict(list)
        for match in matches:
            start, stop = match.span()
            count += 1
            if sample is None:
                left, right = source[max(0, start-40):start], source[stop:stop+40]
                sample = (left + match[0][:160] + right, left + replacement[:160] + right)
            if not apply:
                continue
            if not ends:
                length = 0
                for node in nodes:
                    length += len(node)
                    ends.append(length)
            first = bisect_right(ends, start)
            last = bisect_right(ends, stop - 1)
            for i in range(first, last + 1):
                offset = ends[i] - len(nodes[i])
                edits[i].append((max(0, start-offset), min(len(nodes[i]), stop-offset),
                                 replacement if i == first else ""))
        for i, spans in edits.items():
            node = nodes[i]
            pieces = []
            prev = 0
            for start, stop, insert in spans:
                pieces.extend((node[prev:start], insert))
                prev = stop
            node.replace_with("".join(pieces) + node[prev:])
    return count, sample, soup.decode_contents() if apply and count else body


class EditorStore:
    def __init__(self, directory: Path, job_id: str):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "editor.sqlite3"
        self.asset_prefix = "/api/crawl/" + quote(job_id, safe="") + "/editor/assets/"
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] == 1:
                return
            # SQLite can return BUSY immediately while two first-time openers
            # both upgrade their shared locks to switch the journal mode.
            deadline = time.monotonic() + 30
            while True:
                try:
                    db.execute("PRAGMA journal_mode=WAL").fetchone()
                    break
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.025)
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS draft (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL,
                    cursor INTEGER NOT NULL, metadata TEXT NOT NULL, updated_at TEXT NOT NULL,
                    secret BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS chapters (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, position INTEGER NOT NULL,
                    excluded INTEGER NOT NULL, url TEXT NOT NULL,
                    character_count INTEGER NOT NULL, image_count INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS chapter_position ON chapters(position);
                CREATE TABLE IF NOT EXISTS bodies (
                    id TEXT PRIMARY KEY REFERENCES chapters ON DELETE CASCADE, content_html TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS history (step INTEGER PRIMARY KEY, changes TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, media_type TEXT NOT NULL, data BLOB NOT NULL);
                PRAGMA user_version=1;
                COMMIT;
            """)

    @contextmanager
    def _transaction(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def initialized(self):
        with self._transaction() as db:
            return db.execute("SELECT 1 FROM draft").fetchone() is not None

    @staticmethod
    def _state(db):
        row = db.execute("SELECT * FROM draft").fetchone()
        if row is None:
            raise EditorError("Hãy mở sách để tạo bản nháp trước.")
        return row

    def _check(self, db, revision):
        state = self._state(db)
        if type(revision) is not int or revision != state["revision"]:
            raise EditorConflict("Bản nháp đã thay đổi. Hãy tải lại bản mới nhất rồi thử lại.")
        return state

    def _asset_id(self, url):
        return _asset_id(url, self.asset_prefix)

    def _clean(self, db, html, base):
        from web_to_epub import image_source

        soup = BeautifulSoup(_string(html), "lxml")
        # Resolve lazy/picture sources while their surrounding markup still exists.
        for img in soup.find_all("img"):
            img["src"] = image_source(img)
        for node in list(soup.descendants):
            if isinstance(node, Tag):
                if not node.name:  # ancestor was decomposed
                    continue
                if node.name in _DROP:
                    node.decompose()
                    continue
                if node.name not in _ALLOWED:
                    node.unwrap()
                    continue
                attrs = node.attrs
                node.attrs = {k: attrs[k] for k in ("title", "alt")
                              if k in attrs and (k == "title" or node.name == "img")}
                if node.name in ("a", "img"):
                    key = "src" if node.name == "img" else "href"
                    value = attrs.get(key, "").strip()
                    if self._asset_id(value):
                        if not db.execute("SELECT 1 FROM assets WHERE id=?", (self._asset_id(value),)).fetchone():
                            raise EditorError("Không tìm thấy ảnh trong bản nháp này.")
                        node[key] = value
                    elif not value.startswith("/api/crawl/") and (url := _remote(value, base)):
                        node[key] = url
                    elif node.name == "img":
                        node.decompose()
            elif type(node) is not NavigableString and getattr(node, "parent", None) is not None:
                node.extract()
        return self._body_fields(soup)

    @staticmethod
    def _body_fields(soup):
        return dict(content_html=soup.decode_contents(), image_count=len(soup.find_all("img")),
                    character_count=len(soup.get_text().strip()))

    def _metadata(self, db, changes):
        result = {}
        for key, value in _fields(changes, _DEFAULTS).items():
            if key == "cover":
                if value in (None, ""):
                    value = None
                elif not db.execute("SELECT 1 FROM assets WHERE id=?", (_string(value),)).fetchone():
                    raise EditorError("Không tìm thấy ảnh bìa đã chọn.")
            else:
                value = _string(value)
                if key == "language" and not value.strip():
                    value = "vi"
            result[key] = value
        return result

    @staticmethod
    def _insert(db, row):
        db.execute("""INSERT INTO chapters VALUES
                    (:id,:title,:position,:excluded,:url,:character_count,:image_count)""", row)
        db.execute("INSERT INTO bodies VALUES (:id,:content_html)", row)

    def initialize(self, metadata: dict, chapters: list[dict]):
        with self._transaction(True) as db:
            if db.execute("SELECT 1 FROM draft").fetchone():
                return
            meta = {**_DEFAULTS, **self._metadata(db, metadata)}
            for pos, chapter in enumerate(chapters):
                cid = _string(chapter.get("id"))
                if not cid or db.execute("SELECT 1 FROM chapters WHERE id=?", (cid,)).fetchone():
                    raise EditorError("Mỗi chương phải có một mã riêng và mã chương không được để trống.")
                url = _string(chapter.get("url", ""))
                body = self._clean(db, chapter.get("content_html", ""), _remote(url))
                self._insert(db, dict(id=cid, title=_string(chapter.get("title", "")), position=pos,
                                      excluded=_boolean(chapter.get("excluded", False)), url=url, **body))
            db.execute("INSERT INTO draft VALUES (1,0,0,?,?,?)",
                       (_json(meta), _now(), secrets.token_bytes(32)))

    def _overview(self, db):
        state = self._state(db)
        total, included = db.execute("SELECT count(*),count(CASE WHEN excluded=0 THEN 1 END) FROM chapters").fetchone()
        redo = db.execute("SELECT 1 FROM history WHERE step=?", (state["cursor"]+1,)).fetchone()
        return dict(revision=state["revision"], metadata=json.loads(state["metadata"]),
                    chapter_count=total, included_count=included, updated_at=state["updated_at"],
                    can_undo=state["cursor"] > 0, can_redo=bool(redo))

    def overview(self):
        with self._transaction() as db:
            return self._overview(db)

    def chapters(self, page=0, query=""):
        if type(page) is not int or not 0 <= page <= (2**63-1)//100:
            raise EditorError("Số trang không hợp lệ.")
        with self._transaction() as db:
            self._state(db)
            db.create_function("casefold", 1, str.casefold, deterministic=True)
            where = " WHERE instr(casefold(title), ?)" if query else ""
            folded = _string(query).casefold()
            args = (folded,) if where else ()
            total = db.execute("SELECT count(*) FROM chapters" + where, args).fetchone()[0]
            rows = db.execute(f"SELECT {_SUMMARY} FROM chapters" + where + " ORDER BY position LIMIT 100 OFFSET ?",
                              (*args, page*100))
            return dict(items=[_chapter_dict(row) for row in rows], total=total, page=page, page_size=100)

    @staticmethod
    def _chapter(db, cid):
        return _chapter_dict(db.execute(f"SELECT {_FULL} FROM {_JOIN} WHERE id=?", (_string(cid),)).fetchone())

    def chapter(self, chapter_id):
        with self._transaction() as db:
            return self._chapter(db, chapter_id)

    def _replay(self, db, changes, forward):
        for kind, cid, delta in changes if forward else reversed(changes):
            if kind == "insert":
                pos = delta["position"]
                if forward:
                    db.execute("UPDATE chapters SET position=position+1 WHERE position>=?", (pos,))
                    self._insert(db, delta)
                else:
                    db.execute("DELETE FROM chapters WHERE id=?", (cid,))
                    db.execute("UPDATE chapters SET position=position-1 WHERE position>?", (pos,))
                continue
            if kind == "metadata":
                meta = json.loads(self._state(db)["metadata"])
                meta.update({k: pair[int(forward)] for k, pair in delta.items()})
                db.execute("UPDATE draft SET metadata=?", (_json(meta),))
                continue
            for key, pair in delta.items():
                if key == "content_html":
                    start, removed, added = pair
                    if not forward:
                        removed, added = added, removed
                    body = db.execute("SELECT content_html FROM bodies WHERE id=?", (cid,)).fetchone()[0]
                    db.execute("UPDATE bodies SET content_html=? WHERE id=?",
                               (body[:start] + added + body[start+len(removed):], cid))
                else:
                    # Columns here come only from internally constructed journal entries.
                    db.execute(f"UPDATE chapters SET {key}=? WHERE id=?", (pair[int(forward)], cid))

    @staticmethod
    def _advance(db, cursor):
        db.execute("UPDATE draft SET cursor=?,revision=revision+1,updated_at=?", (cursor, _now()))

    def _commit(self, db, state, changes):
        if changes:
            step = state["cursor"] + 1
            self._replay(db, changes, True)
            db.execute("DELETE FROM history WHERE step>=?", (step,))
            db.execute("INSERT INTO history VALUES (?,?)", (step, _json(changes)))
            self._advance(db, step)
        return self._overview(db)

    @staticmethod
    def _delta(old, new):
        return {key: _splice(old[key], value) if key == "content_html" else [old[key], value]
                for key, value in new.items() if old[key] != value}

    def metadata_update(self, metadata: dict, revision: int):
        with self._transaction(True) as db:
            state = self._check(db, revision)
            diff = self._delta(json.loads(state["metadata"]), self._metadata(db, metadata))
            return self._commit(db, state, [("metadata", None, diff)] if diff else [])

    def chapter_update(self, id, changes: dict, revision: int):
        with self._transaction(True) as db:
            state = self._check(db, revision)
            old = self._chapter(db, id)
            fields = dict(_fields(changes, ("title", "content_html", "excluded")))
            if "content_html" in fields:
                fields.update(self._clean(db, fields["content_html"], _remote(old["url"])))
            if "title" in fields:
                _string(fields["title"])
                if fields["title"] != old["title"]:
                    renamed = _rename_heading(fields.get("content_html", old["content_html"]),
                                              old["title"], fields["title"])
                    if renamed is not None:
                        fields.update(self._body_fields(renamed))
            if "excluded" in fields:
                _boolean(fields["excluded"])
            diff = self._delta(old, fields)
            overview = self._commit(db, state, [("edit", id, diff)] if diff else [])
            return {**overview, "chapter": self._chapter(db, id)}

    def chapter_add(self, title, content_html, revision, after_id=None):
        with self._transaction(True) as db:
            state = self._check(db, revision)
            if after_id is None:
                pos = db.execute("SELECT count(*) FROM chapters").fetchone()[0]
            else:
                pos = self._chapter(db, after_id)["position"] + 1
            cid = uuid.uuid4().hex
            row = dict(id=cid, title=_string(title), excluded=False, position=pos, url="",
                       **self._clean(db, content_html, ""))
            return {**self._commit(db, state, [("insert", cid, row)]), "chapter_id": cid}

    def chapter_move(self, id, direction: str, revision):
        with self._transaction(True) as db:
            state = self._check(db, revision)
            if direction not in ("up", "down"):
                raise EditorError("Hãy chọn di chuyển chương lên hoặc xuống.")
            pos = self._chapter(db, id)["position"]
            target = pos + (1 if direction == "down" else -1)
            other = db.execute("SELECT id FROM chapters WHERE position=?", (target,)).fetchone()
            changes = []
            if other:
                changes = [("edit", id, {"position": [pos, target]}),
                           ("edit", other[0], {"position": [target, pos]})]
            return self._commit(db, state, changes)

    def _travel(self, revision, forward):
        with self._transaction(True) as db:
            state = self._check(db, revision)
            cursor = state["cursor"]
            row = db.execute("SELECT changes FROM history WHERE step=?", (cursor + int(forward),)).fetchone()
            if row is None:
                raise EditorError("Không còn thao tác nào để hoàn tác hoặc làm lại.")
            self._replay(db, json.loads(row[0]), forward)
            self._advance(db, cursor + (1 if forward else -1))
            return self._overview(db)

    def undo(self, revision):
        return self._travel(revision, False)

    def redo(self, revision):
        return self._travel(revision, True)

    def asset_add(self, data: bytes, filename: str):
        if not isinstance(data, bytes) or len(data) > 10 * 1024 * 1024:
            raise EditorError("Ảnh tải lên phải có dung lượng tối đa 10 MiB.")
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            media = "image/png"
        elif data.startswith(b"\xff\xd8\xff"):
            media = "image/jpeg"
        elif data.startswith((b"GIF87a", b"GIF89a")):
            media = "image/gif"
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            media = "image/webp"
        else:
            raise EditorError("Hãy chọn ảnh định dạng PNG, JPEG, GIF hoặc WebP.")
        cid = hashlib.sha256(data).hexdigest()
        with self._transaction(True) as db:
            db.execute("INSERT OR IGNORE INTO assets VALUES (?,?,?)", (cid, media, data))
        return dict(id=cid, url=self.asset_prefix + cid, media_type=media)

    def asset(self, id):
        with self._transaction() as db:
            row = db.execute("SELECT data,media_type FROM assets WHERE id=?", (_string(id),)).fetchone()
            if row is None:
                raise EditorError("Không tìm thấy ảnh trong bản nháp này.")
            return tuple(row)

    def _search(self, db, state, params, token, apply):
        _fields(params, ("find", "replace", "mode", "case_sensitive", "chapter_ids", "revision", "preview_token"))
        find = _string(params.get("find"))
        replacement = _string(params.get("replace", ""))
        mode = params.get("mode", "text")
        sensitive = _boolean(params.get("case_sensitive", True))
        ids = params.get("chapter_ids")
        if ids is not None:
            if not isinstance(ids, list):
                raise EditorError("Danh sách chương đã chọn không hợp lệ.")
            ids = sorted({_string(cid) for cid in ids})
        if not 0 < len(find) <= 1000 or len(replacement) > 5000 or mode not in ("text", "line"):
            raise EditorError("Hãy chọn chế độ tìm hợp lệ, nhập từ 1 đến 1000 ký tự để tìm và tối đa 5000 ký tự để thay thế.")
        expr = re.escape(find)
        if mode == "line":
            expr = r"\s+".join(re.escape(word) for word in find.split())
            if not expr:
                raise EditorError("Hãy nhập một dòng có nội dung để tìm.")
        pattern = re.compile(expr, 0 if sensitive else re.IGNORECASE)
        proof = _json([state["revision"], find, replacement, mode, sensitive, ids]).encode()
        digest = hmac.digest(state["secret"], proof, "sha256").hex()
        if apply and (not isinstance(token, str) or not hmac.compare_digest(token.encode(), digest.encode())):
            raise EditorConflict("Hãy xem trước lại với nội dung và phạm vi thay thế hiện tại rồi xác nhận.")
        where, args = "", ()
        if ids is not None:
            where = " WHERE id IN (SELECT value FROM json_each(?))"
            args = (_json(ids),)
            if db.execute("SELECT count(*) FROM chapters" + where, args).fetchone()[0] != len(ids):
                raise EditorError("Một chương đã chọn không có trong bản nháp.")
        changes, samples = [], []
        total = affected = 0
        for row in db.execute(f"SELECT {_FULL} FROM {_JOIN}" + where + " ORDER BY position", args):
            count, sample, body = _replace_body(row["content_html"], pattern, replacement, mode == "line", apply)
            if count:
                total += count
                affected += 1
                if len(samples) < 20:
                    samples.append(dict(id=row["id"], title=row["title"], before=sample[0], after=sample[1], count=count))
                if apply and body != row["content_html"]:
                    fields = self._body_fields(BeautifulSoup(body, "html.parser"))
                    changes.append(("edit", row["id"], self._delta(row, fields)))
        counts = dict(match_count=total, chapter_count=affected)
        if apply:
            return {**self._commit(db, state, changes), **counts}
        return dict(preview_token=digest, revision=state["revision"], samples=samples, **counts)

    def replace_preview(self, params: dict, revision: int):
        with self._transaction() as db:
            return self._search(db, self._check(db, revision), params, None, False)

    def replace_apply(self, params, revision, preview_token):
        with self._transaction(True) as db:
            return self._search(db, self._check(db, revision), params, preview_token, True)

    def snapshot(self, revision: int):
        with self._transaction() as db:
            state = self._check(db, revision)
            meta = json.loads(state["metadata"])
            if not meta["title"].strip():
                raise EditorError("Hãy nhập tên sách trước khi xuất EPUB.")
            if not re.fullmatch(r"(?:[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*|[ixIX](?:-[a-zA-Z0-9]{1,8})+)",
                                meta["language"]):
                raise EditorError("Mã ngôn ngữ không hợp lệ. Ví dụ mã tiếng Việt là vi, mã tiếng Anh là en.")
            chapters = [_chapter_dict(row) for row in db.execute(
                f"SELECT {_FULL} FROM {_JOIN} WHERE excluded=0 ORDER BY position")]
            if not chapters:
                raise EditorError("Hãy chọn ít nhất một chương để xuất EPUB.")
            for row in chapters:
                if not row["title"].strip():
                    raise EditorError(f"Hãy nhập tên cho chương ở vị trí {row['position'] + 1} trước khi xuất EPUB.")
                if not (row["character_count"] or row["image_count"]):
                    raise EditorError(f"Hãy thêm nội dung hoặc bỏ chọn chương «{row['title'] or row['id']}» trước khi xuất EPUB.")
            return dict(metadata=meta, chapters=chapters)

    def export_epub(self, snapshot: dict, output: Path, on_progress=None):
        """Report (prepared chapter count, total, title) before archive publication."""
        from web_to_epub import embed_images, write_epub_atomically

        output = Path(output)
        if output.exists():
            raise EditorError("Tệp đã tồn tại. Hãy chọn tên tệp mới để xuất bản EPUB đã chỉnh sửa.")
        meta = snapshot["metadata"]
        book = epub.EpubBook()
        book.set_identifier(str(uuid.uuid4()))
        book.set_title(meta["title"])
        book.set_language(meta["language"])
        if meta["author"]:
            book.add_author(meta["author"], role="aut", uid="author")
        if meta["translator"]:
            book.add_metadata("DC", "contributor", meta["translator"],
                              {"id": "translator", "{http://www.idpf.org/2007/opf}role": "trl"})
            book.add_metadata(None, "meta", "trl", {"refines": "#translator", "property": "role",
                                                    "scheme": "marc:relators"})
        if meta["description"]:
            book.add_metadata("DC", "description", meta["description"])
        style = epub.EpubItem(uid="style", file_name="style/default.css", media_type="text/css",
                              content=b'body { font-family: Arial, "Noto Sans", sans-serif; line-height: 1.8; } '
                                      b'img { max-width: 100%; height: auto; }')
        book.add_item(style)
        local = {}
        if meta["cover"]:
            cid = meta["cover"]
            data, media = self.asset(cid)
            local[cid] = f"images/{cid}.{_EXT[media]}"
            book.set_cover(local[cid], data)
            cover_page = book.get_item_with_id("cover")
            cover_page.title = "Ảnh bìa"
            cover_page.lang = meta["language"]
            book.guide.append({"type": "cover", "title": cover_page.title, "href": cover_page.file_name})

        chapters, remote = [], {}
        for i, row in enumerate(snapshot["chapters"], 1):
            soup = BeautifulSoup(row["content_html"], "html.parser")
            # Keep local URLs out of the downloader even when the source has a remote base.
            refs = []
            for tag in soup.find_all(["img", "a"]):
                key = "src" if tag.name == "img" else "href"
                cid = self._asset_id(tag.get(key, ""))
                if cid:
                    if cid not in local:
                        data, media = self.asset(cid)
                        local[cid] = f"images/{cid}.{_EXT[media]}"
                        book.add_item(epub.EpubItem(uid="asset_" + cid, file_name=local[cid],
                                                   media_type=media, content=data))
                    refs.append((tag, key, local[cid]))
                    del tag[key]
            image_count = len(soup.find_all("img"))
            embed_images(book, soup, _remote(row["url"]), remote)
            if len(soup.find_all("img")) != image_count:
                raise EditorError(f"Không tải được ảnh trong chương «{row['title']}». Hãy kiểm tra ảnh rồi xuất lại.")
            for tag, key, path in refs:
                tag[key] = path
            title = row["title"]
            headings = soup.find_all(re.compile("^h[1-6]$"))
            if title and not any(h.get_text().split() == title.split() for h in headings):
                heading = soup.new_tag("h1")
                heading.string = title
                soup.insert(0, heading)
            chapter = epub.EpubHtml(title=title, file_name=f"chapter_{i}.xhtml", lang=meta["language"])
            chapter.add_item(style)
            chapter.content = "<html><body><div>" + soup.decode_contents() + "</div></body></html>"
            book.add_item(chapter)
            chapters.append(chapter)
            if on_progress is not None:
                on_progress(i, len(snapshot["chapters"]), title)
        book.toc = chapters
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = ["nav", *chapters]
        if meta["cover"]:
            book.spine.insert(0, "cover")
        # Another export can claim the same name while remote images are being
        # downloaded. Publish the finished archive only if that name is still free.
        with TemporaryDirectory(dir=output.parent) as staging:
            finished = Path(staging) / "edited.epub"
            write_epub_atomically(str(finished), book)
            try:
                if os.name == "nt":
                    os.rename(finished, output)
                else:
                    os.link(finished, output)
            except FileExistsError as error:
                raise EditorError("Tên tệp này đã được sử dụng. Hãy chọn tên mới để xuất EPUB.") from error


def export_updated_draft(root, source_id, target_id, chapters, output, imported_urls=None):
    """Carry the current draft forward and append chapters with unseen URLs."""
    source_path = (root / source_id / "editor.sqlite3").resolve()
    if not source_path.is_file():
        return None

    with closing(sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True, timeout=30)) as source:
        source.row_factory = sqlite3.Row
        source.execute("BEGIN")
        if source.execute("PRAGMA user_version").fetchone()[0] == 0:
            return None
        state = source.execute("SELECT metadata FROM draft").fetchone()
        if state is None:
            return None
        if (root / target_id / "editor.sqlite3").resolve() == source_path:
            raise EditorConflict("The updated draft requires a different job folder.")

        output = Path(output)
        if output.exists():
            raise EditorConflict("The EPUB output already exists.")
        target = EditorStore(root / target_id, target_id)
        source_prefix = "/api/crawl/" + quote(source_id, safe="") + "/editor/assets/"
        with target._transaction(True) as db:
            if db.execute("SELECT 1 FROM draft").fetchone() is None:
                db.executemany("INSERT OR IGNORE INTO assets VALUES (?,?,?)",
                               source.execute("SELECT id,media_type,data FROM assets"))
                # A draft imported from an edited EPUB has no URL fields.
                urls = set(imported_urls or ())
                position = 0
                for row in source.execute(f"SELECT {_FULL} FROM {_JOIN} ORDER BY position"):
                    chapter = dict(row)
                    chapter["position"] = position
                    if source_prefix in chapter["content_html"]:
                        soup = BeautifulSoup(chapter["content_html"], "html.parser")
                        changed = False
                        for tag in soup.find_all(["img", "a"]):
                            key = "src" if tag.name == "img" else "href"
                            asset_id = _asset_id(tag.get(key, ""), source_prefix)
                            if asset_id:
                                tag[key] = target.asset_prefix + asset_id
                                changed = True
                        if changed:
                            chapter["content_html"] = soup.decode_contents()
                    target._insert(db, chapter)
                    urls.add(chapter["url"])
                    position += 1
                for name, html, url in chapters:
                    if not url or url in urls:
                        continue
                    body = target._clean(db, html, _remote(_string(url)))
                    target._insert(db, dict(id=uuid.uuid4().hex, title=_string(name), position=position,
                                            excluded=False, url=url, **body))
                    urls.add(url)
                    position += 1
                db.execute("INSERT INTO draft VALUES (1,0,0,?,?,?)",
                           (state["metadata"], _now(), secrets.token_bytes(32)))
            revision = target._state(db)["revision"]

    snapshot = target.snapshot(revision)
    target.export_epub(snapshot, output)
    return snapshot["metadata"]
