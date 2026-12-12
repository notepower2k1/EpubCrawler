import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from functools import lru_cache
from io import BytesIO
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def disable_windows_quick_edit() -> None:
    """Prevent console text selection from pausing the Flask/crawler process."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint()
        if handle and kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            enable_extended_flags = 0x0080
            enable_quick_edit_mode = 0x0040
            kernel32.SetConsoleMode(
                handle, (mode.value | enable_extended_flags) & ~enable_quick_edit_mode
            )
    except (AttributeError, OSError):
        # No attached Windows console (for example, when started as a service).
        pass


disable_windows_quick_edit()

log = logging.getLogger("werkzeug")
log.setLevel(logging.INFO)
log.disabled = False

from flask import Flask, jsonify, request, send_file, abort, Response
from flask_cors import CORS
from bs4 import BeautifulSoup
from job_store import JobStore
from book_library import group_books, story_key
from epub_reader import spine as epub_spine, chapter_html as epub_chapter, image_asset, epub_quality
from editor_api import register_editor
from book_editor import EditorError
from book_sync import saved_draft, reading_path, draft_info
from import_api import register_import
from setup_api import register_setup

from web_to_epub import (
    browser_options, create_output_multi, single_tab,
    crawl_current_chapter,
    crawl_mode,
    extract_chapter_links,
    extract_content,
    extract_page_content,
    fetch_page_html,
    get_all_pagination_pages,
    normalize_content_text,
    normalize_exclude_selectors,
    parse_cookies,
    retry_queued_chapters,
    selected_content_text,
    select_chapter_link_elements,
    wait_for_valid_page_content,
)

app = Flask(__name__)
CORS(app, origins=[r"^chrome-extension://[a-p]{32}$", r"^http://(localhost|127\.0\.0\.1)(:\d+)?$"])


@app.before_request
def local_access():
    host = request.host.partition(":")[0].lower()
    origin = request.headers.get("Origin")
    if host not in {"localhost", "127.0.0.1"}:
        abort(403)
    if origin and origin != request.host_url.rstrip("/") and not re.fullmatch(
        r"chrome-extension://[a-p]{32}", origin
    ):
        abort(403)
    if request.path.startswith("/api/update/") and origin != request.host_url.rstrip("/"):
        abort(403)
    if request.headers.get("Sec-Fetch-Site") == "cross-site" and not origin and request.method != "GET":
        abort(403)

BASE_DIR = Path(__file__).parent
DATA_DIR = Path(os.environ.get("WEBTOEPUB_DATA_DIR", BASE_DIR))
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = DATA_DIR / "sites_config.json"
OUTPUT_DIR = DATA_DIR / "output"
LOG_DIR = DATA_DIR / "logs"
CHECKPOINT_DIR = DATA_DIR / "checkpoints"
OUTPUT_DIR.mkdir(exist_ok=True)
LOG_DIR.mkdir(exist_ok=True)
CHECKPOINT_DIR.mkdir(exist_ok=True)

jobs = {}
scan_plans = {}
scan_plan_lock = threading.Lock()
SCAN_PLAN_TTL = 20 * 60


def save_scan_plan(settings, chapters, pagination, requires_js, cdp_url):
    token = uuid.uuid4().hex
    with scan_plan_lock:
        now = time.monotonic()
        for key in list(scan_plans):
            if scan_plans[key]["expires"] <= now:
                del scan_plans[key]
        if len(scan_plans) >= 12:
            del scan_plans[next(iter(scan_plans))]
        scan_plans[token] = {
            "expires": now + SCAN_PLAN_TTL, "settings": settings,
            "chapters": chapters, "requires_js": requires_js,
            "cdp_url": cdp_url, "partial": pagination.get("reason") == "blocked",
        }
    return token
job_chapters = {}
job_parameters = {}
OUTPUT_FORMATS = {"epub", "html", "md", "txt"}
job_log_lock = threading.Lock()
checkpoint_lock = threading.Lock()
job_cancel_events = {}
history = JobStore(DATA_DIR / "history.sqlite3")
history_lock = threading.Lock()


def persist_job(job_id):
    if job_id in jobs:
        with history_lock:
            history.save(job_id, jobs[job_id], job_parameters.get(job_id))


def recover_story_source(job_id, job):
    config = job.setdefault("config", {})
    if config.get("source_url") or config.get("url"):
        return
    path = LOG_DIR / f"{job_id}.log"
    if not path.is_file():
        return
    with path.open(encoding="utf-8", errors="replace") as log_file:
        start = next((line for _, line in zip(range(30), log_file) if "START " in line and "url=" in line), "")
    match = re.search(r"\bsource=(https?://\S+)", start) or re.search(r"\burl=(https?://\S+)", start)
    if match:
        config["source_url"] = match.group(1)
        config["site"] = urlsplit(match.group(1)).netloc
        job.setdefault("test_only", "START test-crawl" in start)


def restore_history():
    for job_id, saved in history.load().items():
        job = saved["job"]
        job["output"] = str(OUTPUT_DIR / f"{job_id}.{job.get('format', 'epub')}")
        recover_story_source(job_id, job)
        if job.get("status") in {"queued", "running", "cancelling", "exporting"}:
            job.update(status="interrupted", current="Backend đã khởi động lại. Các chương đã lưu vẫn còn.")
        jobs[job_id] = job
        items = checkpoint_items(job_id)
        history.index_chapters(job_id, items, replace=True)
        if items:
            job["checkpoint_count"] = len(items)
            job["completed"] = sum(item.get("status") == "success" for item in items)
            skipped = [{"index": item["index"], "name": item["name"], "url": item["url"],
                        "reason": item.get("error", "")} for item in items if item.get("status") == "skipped"]
            job["retry_queue"] = skipped
            job["skipped_chapters"] = skipped
            job["skipped"] = len(skipped)
        if saved.get("parameters"):
            job_parameters[job_id] = {**saved["parameters"], "cookies": ""}
        persist_job(job_id)
    # Adopt older checkpoints/exports so the library also shows work from before history existed.
    ids = {p.name for p in CHECKPOINT_DIR.iterdir() if p.is_dir()}
    ids.update(p.stem for p in OUTPUT_DIR.iterdir() if p.suffix.lstrip(".") in OUTPUT_FORMATS)
    for job_id in ids:
        if job_id in jobs or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", job_id):
            continue
        items = checkpoint_items(job_id)
        outputs = [OUTPUT_DIR / f"{job_id}.{fmt}" for fmt in sorted(OUTPUT_FORMATS)]
        output = next((p for p in outputs if p.is_file()), None)
        saved = sum(item.get("status") == "success" for item in items)
        first = next((item for item in items if item.get("title")), {})
        stamp = datetime.fromtimestamp((output or CHECKPOINT_DIR / job_id).stat().st_mtime).astimezone().isoformat(timespec="seconds")
        jobs[job_id] = {
            "status": "done" if output else "interrupted", "format": output.suffix[1:] if output else "epub",
            "output": str(output or OUTPUT_DIR / f"{job_id}.epub"), "config": {"book_title": first.get("title", f"Lượt tải {job_id}")},
            "total": len(items), "progress": len(items), "completed": saved,
            "skipped": len(items) - saved, "checkpoint_count": len(items),
            "created_at": stamp, "current": "", "retry_queue": [],
        }
        recover_story_source(job_id, jobs[job_id])
        persist_job(job_id)


def restore_chapter_results(job_id):
    if job_id not in job_chapters:
        job_chapters[job_id] = {}
        for item in checkpoint_items(job_id):
            if item.get("status") == "success":
                content = (CHECKPOINT_DIR / job_id / f"{item['index']:06d}.html").read_text(encoding="utf-8")
                job_chapters[job_id][item["index"]] = (item["name"], content, item["url"], item["title"])


def append_job_log(job_id: str, message: str) -> None:
    """Append timestamped diagnostic lines without recording cookies/secrets."""
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    lines = str(message).rstrip().splitlines() or [""]
    with job_log_lock:
        with open(LOG_DIR / f"{job_id}.log", "a", encoding="utf-8") as file:
            for line in lines:
                file.write(f"[{timestamp}] {line}\n")
    persist_job(job_id)


def _checkpoint_path(job_id: str, suffix: str = "") -> Path:
    if Path(job_id).name != job_id:
        raise ValueError("Invalid job id")
    directory = CHECKPOINT_DIR / job_id
    directory.mkdir(exist_ok=True)
    return directory / suffix


def _atomic_write(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _chapter_flags(content: str, title: str, exclude_selectors=None) -> tuple[list[str], int, int]:
    soup = BeautifulSoup(content or "", "lxml")
    text_length = len(normalize_content_text(soup.get_text(" ", strip=True)))
    images = soup.find_all("img")
    flags = []
    if images:
        flags.append("has-images")
    if text_length < 200:
        flags.append("short-content")
    if not str(title or "").strip() or str(title).strip().lower() == "untitled":
        flags.append("missing-title")
    for selector in normalize_exclude_selectors(exclude_selectors):
        try:
            if soup.select(selector):
                flags.append("exclude-remains")
                break
        except Exception:
            flags.append("invalid-exclude-selector")
            break
    return flags, text_length, len(images)


def save_chapter_checkpoint(job_id: str, index: int, result, exclude_selectors=None) -> dict:
    name, content, url, title = result
    flags, character_count, image_count = _chapter_flags(content, title, exclude_selectors)
    metadata = {
        "index": index,
        "status": "success",
        "name": name,
        "title": title,
        "url": url,
        "character_count": character_count,
        "image_count": image_count,
        "flags": flags,
        "needs_review": bool(flags),
        "content_file": f"{index:06d}.html",
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    with checkpoint_lock:
        directory = _checkpoint_path(job_id)
        _atomic_write(directory / f"{index:06d}.html", content or "")
        _atomic_write(directory / f"{index:06d}.json", json.dumps(metadata, ensure_ascii=False, indent=2))
        history.index_chapters(job_id, [metadata])
    return metadata


def save_skipped_checkpoint(job_id: str, chapter: dict) -> dict | None:
    index = chapter.get("index")
    if index is None:
        return None
    metadata = {
        "index": index,
        "status": "skipped",
        "name": chapter.get("name", ""),
        "title": "",
        "url": chapter.get("url", ""),
        "character_count": chapter.get("character_count", 0),
        "image_count": 0,
        "flags": ["skipped"],
        "needs_review": True,
        "error": chapter.get("reason", ""),
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    with checkpoint_lock:
        directory = _checkpoint_path(job_id)
        (directory / f"{index:06d}.html").unlink(missing_ok=True)
        _atomic_write(directory / f"{index:06d}.json", json.dumps(metadata, ensure_ascii=False, indent=2))
        history.index_chapters(job_id, [metadata])
    return metadata


def checkpoint_items(job_id: str) -> list[dict]:
    directory = _checkpoint_path(job_id)
    items = []
    for path in directory.glob("*.json"):
        try:
            item = checkpoint_metadata(path, path.stat().st_mtime_ns)
            items.append(item)
        except (OSError, ValueError):
            continue
    return sorted(items, key=lambda item: item.get("index", 0))


@lru_cache(maxsize=12000)
def checkpoint_metadata(path, modified):
    return json.loads(path.read_text(encoding="utf-8"))


def log_workflow_start(job_id: str, description: str) -> float:
    """Log a workflow's wall-clock start time and return its monotonic start."""
    print(
        f"\n[Job {job_id}] Workflow started: {datetime.now().astimezone().isoformat(timespec='seconds')} — {description}",
        flush=True,
    )
    return time.monotonic()


def log_workflow_end(job_id: str, started_at: float, outcome: str) -> None:
    persist_job(job_id)
    elapsed = time.monotonic() - started_at
    print(
        f"[Job {job_id}] Workflow ended: {datetime.now().astimezone().isoformat(timespec='seconds')} — {outcome} ({elapsed:.1f}s)",
        flush=True,
    )


def load_configs() -> dict:
    path = CONFIG_FILE if CONFIG_FILE.exists() else BASE_DIR / "sites_config.json"
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_configs(configs: dict):
    _atomic_write(CONFIG_FILE, json.dumps(configs, ensure_ascii=False, indent=2))


def _url_pattern(url: str) -> str:
    return re.sub(r"\d+", "{n}", str(url).split("#", 1)[0])


@app.route("/api/configs", methods=["GET"])
def list_configs():
    configs = load_configs()
    return jsonify({"sites": list(configs.keys()), "count": len(configs)})


@app.route("/api/configs/<site>", methods=["GET"])
def get_config(site):
    configs = load_configs()
    if site not in configs:
        return jsonify({"error": f"Site '{site}' not found"}), 404
    return jsonify(configs[site])


@app.route("/api/configs", methods=["POST"])
def save_config():
    data = request.json
    if not data or "site" not in data:
        return jsonify({"error": "Missing 'site' field"}), 400

    configs = load_configs()
    site = data["site"]
    configs[site] = {
        "name": data.get("name", site),
        "chapter_list_selector": data.get("chapter_list_selector", ""),
        "content_selector": data.get("content_selector", ""),
        "title_selector": data.get("title_selector", ""),
        "chapter_name_filter": data.get("chapter_name_filter", r"chương|chapter|\d+"),
        "pagination_pattern": data.get("pagination_pattern", ""),
        "requires_js": data.get("requires_js", False),
        "exclude_selectors": normalize_exclude_selectors(data.get("exclude_selectors")),
    }
    save_configs(configs)
    return jsonify({"message": f"Config for '{site}' saved", "config": configs[site]})


@app.route("/api/configs/<site>", methods=["DELETE"])
def delete_config(site):
    configs = load_configs()
    if site not in configs:
        return jsonify({"error": f"Site '{site}' not found"}), 404
    del configs[site]
    save_configs(configs)
    return jsonify({"message": f"Config for '{site}' deleted"})


# One FIFO worker for full books. Samples stay interactive while another book downloads.
queue_lock = threading.RLock()
waiting_books = []
worker_running = False


def queue_worker():
    global worker_running
    while True:
        with queue_lock:
            if not waiting_books:
                worker_running = False
                return
            job_id, run = waiting_books.pop(0)
            jobs[job_id]["status"] = "running"
        try:
            run()
        except Exception as exc:
            jobs[job_id]["status"] = f"error: {exc}"
            app.logger.exception("Book worker failed for %s", job_id)
        finally:
            job_cancel_events.pop(job_id, None)


def plan_file(job_id):
    return _checkpoint_path(job_id, "chapters.plan")


def read_plan(job_id):
    path = plan_file(job_id)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def crawl_source(job_id):
    while job_id in jobs and jobs[job_id].get("source_job_id"):
        job_id = jobs[job_id]["source_job_id"]
    return job_id


def actions(job_id):
    job = jobs[job_id]
    source = crawl_source(job_id)
    cfg = jobs.get(source, {}).get("config", {})
    supported = bool(source in job_parameters and cfg.get("url") and cfg.get("chapter_list_selector"))
    status = job.get("status", "")
    with queue_lock:
        position = next((i for i, (key, _) in enumerate(waiting_books, 1) if key == job_id), None)
    return {
        "queue_position": position,
        "can_resume": supported and source == job_id and (
            status in {"interrupted", "cancelled"} or status.startswith("error")),
        "can_update": supported and status == "done",
    }


@app.post("/api/crawl/<job_id>/resume")
@app.post("/api/crawl/<job_id>/update")
def continue_book(job_id):
    with queue_lock:
        if job_id not in jobs:
            abort(404)
        mode = request.path.rsplit("/", 1)[1]
        if not actions(job_id)["can_" + mode]:
            return jsonify(error="Lượt tải này chưa hỗ trợ thao tác đã chọn."), 409
        source = crawl_source(job_id)
        job = jobs[source]
        if any(j.get("status") in {"queued", "running", "cancelling"} and not j.get("test_only")
               and story_key(key, j) == story_key(source, job) for key, j in jobs.items()):
            return jsonify(error="Truyện này đang tải hoặc đã nằm trong hàng đợi."), 409
        data = {**job["config"], **job_parameters[source], "output_format": job["format"]}
        return submit_book(data, source, mode, job_id)


@app.route("/api/crawl", methods=["POST"])
def start_crawl():
    with queue_lock:
        return submit_book(request.json)


def submit_book(data, source=None, mode="download", requested_id=None):
    global worker_running
    site = data.get("site", "")
    url = data.get("url", "")
    book_title = str(data.get("book_title") or "").strip()
    output_format = data.get("output_format", "epub").lower()
    try:
        cdp_tabs = max(1, min(5, int(data.get("cdp_tabs", 3))))
    except (TypeError, ValueError):
        return jsonify({"error": "CDP tab count must be a number from 1 to 5"}), 400

    if not url:
        return jsonify({"error": "Missing 'url'"}), 400
    if output_format not in OUTPUT_FORMATS:
        return jsonify({"error": "Unsupported output format"}), 400

    configs = load_configs()
    cfg = configs.get(site, {})
    manual_selectors = data.get("chapter_list_selector") and data.get("content_selector")
    if not cfg and not manual_selectors:
        return jsonify({"error": f"Site config '{site}' not found. Pick chapter list/content or create a config first."}), 400

    content_selector = str(
        data.get("content_selector") or cfg.get("content_selector") or "body"
    ).strip()
    title_selector = str(data.get("title_selector", cfg.get("title_selector")) or "").strip()
    chapter_list_selector = str(
        data.get("chapter_list_selector")
        or cfg.get("chapter_list_selector")
        or 'a[href*="chuong="]'
    ).strip()
    pagination_value = data["pagination_pattern"] if "pagination_pattern" in data else cfg.get("pagination_pattern", "")
    pagination_pattern = str(pagination_value or "").strip()
    exclude_value = data["exclude_selectors"] if "exclude_selectors" in data else cfg.get("exclude_selectors", [])
    exclude_selectors = normalize_exclude_selectors(exclude_value)
    requires_js = data.get("requires_js", cfg.get("requires_js", False))
    delay = data.get("delay", 2)
    try:
        max_pages = max(0, int(data.get("max_pages", 0) or 0))
    except (TypeError, ValueError):
        return jsonify({"error": "max_pages must be a non-negative integer"}), 400
    cookies = data.get("cookies", "")
    cdp_url = data.get("cdp_url", "")
    planned_chapters = read_plan(source) if mode == "resume" else None
    token = data.get("scan_token")
    if token:
        settings = (url, chapter_list_selector, content_selector, title_selector,
                    tuple(exclude_selectors), pagination_pattern, max_pages)
        with scan_plan_lock:
            plan = scan_plans.get(token) if isinstance(token, str) else None
        if not plan or plan["expires"] <= time.monotonic() or plan["settings"] != settings:
            return jsonify({"error": "Danh sách đã hết hạn hoặc cấu hình đã đổi. Hãy quét lại."}), 409
        if plan["partial"] and data.get("accept_partial") is not True:
            return jsonify({"error": "Hãy xác nhận chỉ tải các chương đã tìm được."}), 409
        planned_chapters = plan["chapters"]
        requires_js = plan["requires_js"]
        cdp_url = plan["cdp_url"]
    if cookies:
        cookie_count = len([c for c in cookies.split(";") if "=" in c])
        print(f"Received {cookie_count} cookies from extension")
    if cdp_url:
        cdp_url = cdp_url.replace("localhost", "127.0.0.1")
        if not cdp_url.startswith("http://") and not cdp_url.startswith("https://"):
            cdp_url = "http://" + cdp_url
        print(f"Using CDP: {cdp_url}")

    job_id = str(uuid.uuid4())[:8]
    output_file = str(OUTPUT_DIR / f"{job_id}.{output_format}")
    cancel_event = threading.Event()
    job_cancel_events[job_id] = cancel_event

    jobs[job_id] = {
        "status": "queued",
        "operation": mode,
        "created_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
        "previous_job_id": source,
        "draft_sources": list(dict.fromkeys([requested_id, source, *jobs[source].get("draft_sources", [])])) if source else [],
        "output": output_file,
        "log_url": f"/api/crawl/{job_id}/log",
        "dashboard_url": f"/dashboard/{job_id}",
        "format": output_format,
        "progress": 0,
        "total": 0,
        "current": "",
        "completed": 0,
        "skipped": 0,
        "failed": 0,
        "cancel_requested": False,
        "checkpoint_count": 0,
        "config": {
            "url": url,
            "site": site,
            "book_title": book_title,
            "author": str(data.get("author") or "").strip()[:200],
            "cover_url": str(data.get("cover_url") or "").strip()[:2048],
            "chapter_list_selector": chapter_list_selector,
            "content_selector": content_selector,
            "title_selector": title_selector,
            "exclude_selectors": exclude_selectors,
            "pagination_pattern": pagination_pattern,
            "max_pages": max_pages,
            "requires_js": requires_js,
        },
        "skipped_chapters": [],
        "retry_queue": [],
    }
    if planned_chapters:
        _atomic_write(_checkpoint_path(job_id, "chapters.plan"), json.dumps(planned_chapters, ensure_ascii=False))
        jobs[job_id]["total"] = len(planned_chapters)
    job_parameters[job_id] = {
        "cdp_tabs": cdp_tabs,
        "content_selector": content_selector,
        "book_title": book_title,
        "title_selector": title_selector,
        "chapter_list_selector": chapter_list_selector,
        "pagination_pattern": pagination_pattern,
        "exclude_selectors": exclude_selectors,
        "requires_js": requires_js,
        "delay": delay,
        "cookies": cookies,
        "cdp_url": cdp_url,
    }
    append_job_log(
        job_id,
        f"START all-chapters url={url} site={site} format={output_format} "
        f"max_pages={max_pages} requires_js={requires_js} cdp_tabs={cdp_tabs}",
    )
    append_job_log(
        job_id,
        f"selectors chapter_list={chapter_list_selector} content={content_selector} "
        f"title={title_selector or '<auto>'} book={book_title or '<auto>'} "
        f"pagination={pagination_pattern or '<none>'} "
        f"excludes={exclude_selectors}",
    )

    def run_job():
        started_at = log_workflow_start(job_id, "all-chapters crawl")
        try:
            print(f"[Job {job_id}] Starting crawl: {url}", flush=True)
            print(f"[Job {job_id}] Site: {site}, Max pages: {max_pages}, CDP tabs: {cdp_tabs}", flush=True)
            print(
                f"[Job {job_id}] Chapter selector: {chapter_list_selector} | "
                f"Content selector: {content_selector} | "
                f"Pagination pattern: {pagination_pattern}",
                flush=True,
            )
            
            def progress_callback(processed, total, name, outcome="success"):
                job = jobs[job_id]
                job["progress"] = processed
                job["total"] = total
                job["current"] = name
                if outcome == "success":
                    job["completed"] += 1
                elif outcome == "skipped":
                    job["skipped"] += 1
                else:
                    job["failed"] += 1
                print(f"[Job {job_id}] [{processed}/{total}] {name} ({outcome})", flush=True)
                append_job_log(job_id, f"PROGRESS [{processed}/{total}] {name} ({outcome})")

            def chapter_callback(index, result):
                try:
                    save_chapter_checkpoint(job_id, index, result, exclude_selectors)
                    jobs[job_id]["checkpoint_count"] += 1
                except Exception as exc:
                    append_job_log(job_id, f"CHECKPOINT_ERROR index={index}: {exc}")

            def skipped_callback(index, skipped):
                jobs[job_id]["retry_queue"].append(skipped)
                append_job_log(
                    job_id,
                    f"SKIPPED name={skipped.get('name', '')} url={skipped.get('url', '')} "
                    f"reason={skipped.get('reason', '')} chars={skipped.get('character_count', 0)}",
                )
                try:
                    save_skipped_checkpoint(job_id, skipped)
                    jobs[job_id]["checkpoint_count"] += 1
                except Exception as exc:
                    append_job_log(job_id, f"CHECKPOINT_ERROR skipped index={index}: {exc}")
            
            def prepare_plan(chapters):
                if not chapters:
                    raise RuntimeError("Không tìm thấy chương trong mục lục.")
                links = dict(chapters)
                cached = {}
                # A stopped update can itself have a parent with chapters not yet copied.
                parent = source
                while parent:
                    for item in checkpoint_items(parent):
                        if cancel_event.is_set():
                            raise RuntimeError("Crawl cancelled")
                        key = item.get("url")
                        if item.get("status") != "success" or key in cached:
                            continue
                        path = CHECKPOINT_DIR / parent / f"{item['index']:06d}.html"
                        if path.is_file():
                            content = path.read_text(encoding="utf-8")
                            if content.strip():
                                cached[key] = (item["name"], content, key, item["title"])
                    if jobs.get(parent, {}).get("status") == "done":
                        break
                    parent = jobs.get(parent, {}).get("previous_job_id")
                if cached and not cached.keys() & links.keys() and not planned_chapters:
                    raise RuntimeError("Mục lục đã thay đổi toàn bộ liên kết. Hãy kiểm tra lại bằng bản đọc thử.")
                for key, row in cached.items():
                    links.setdefault(key, row[0])
                plan = list(links.items())
                _atomic_write(plan_file(job_id), json.dumps(plan, ensure_ascii=False))
                jobs[job_id].update(total=len(plan), reused=len(cached), to_fetch=len(plan)-len(cached))
                append_job_log(job_id, f"PLAN total={len(plan)} reused={len(cached)} fetch={len(plan)-len(cached)}")
                return plan, cached

            def export_book(chapters):
                if not source or output_format != "epub":
                    return False
                from book_editor import export_updated_draft
                root = CHECKPOINT_DIR.parent / "edits"
                for draft in jobs[job_id]["draft_sources"]:
                    imported_urls = None
                    if jobs.get(draft, {}).get("source_job_id"):
                        imported_urls = {i["url"] for i in checkpoint_items(crawl_source(draft))
                                         if i.get("status") == "success"}
                    metadata = export_updated_draft(root, draft, job_id, chapters, Path(output_file),
                                                    imported_urls=imported_urls)
                    if metadata:
                        jobs[job_id]["config"].update(book_title=metadata["title"], author=metadata.get("author", ""))
                        jobs[job_id]["merged_draft"] = True
                        return True
                return False

            skipped_chapters = crawl_mode(
                url, content_selector, output_file, delay, requires_js,
                max_pages=max_pages, chapter_list_selector=chapter_list_selector,
                cookies=cookies, cdp_url=cdp_url, progress_callback=progress_callback,
                chapter_callback=chapter_callback, skipped_callback=skipped_callback,
                output_format=output_format, cdp_tabs=cdp_tabs,
                pagination_pattern=pagination_pattern, exclude_selectors=exclude_selectors,
                title_selector=title_selector,
                book_title=book_title,
                book_info=jobs[job_id]["config"],
                planned_chapters=planned_chapters, prepare_plan=prepare_plan, export_book=export_book,
                cancel_event=cancel_event,
                log_callback=lambda message: append_job_log(job_id, message),
            )
            jobs[job_id]["skipped_chapters"] = skipped_chapters
            jobs[job_id]["retry_queue"] = skipped_chapters
            jobs[job_id]["checkpoint_count"] = len(checkpoint_items(job_id))
            jobs[job_id].update(status="done", current="")
            append_job_log(
                job_id,
                f"DONE completed={jobs[job_id]['completed']} skipped={jobs[job_id]['skipped']} "
                f"failed={jobs[job_id]['failed']} output={output_file}",
            )
            print(f"[Job {job_id}] Done! Saved to: {output_file}", flush=True)
            log_workflow_end(job_id, started_at, "completed")
        except Exception as e:
            if cancel_event.is_set():
                jobs[job_id]["status"] = "cancelled"
                jobs[job_id]["current"] = "Cancelled"
                append_job_log(job_id, "CANCELLED")
                checkpoints = checkpoint_items(job_id)
                skipped = [item for item in checkpoints if item.get("status") == "skipped"]
                jobs[job_id]["checkpoint_count"] = len(checkpoints)
                jobs[job_id]["skipped"] = len(skipped)
                jobs[job_id]["skipped_chapters"] = skipped
                jobs[job_id]["retry_queue"] = skipped
                log_workflow_end(job_id, started_at, "cancelled")
            else:
                jobs[job_id]["status"] = f"error: {e}"
                jobs[job_id]["skipped_chapters"] = jobs[job_id]["retry_queue"]
                append_job_log(job_id, f"ERROR {e}")
                print(f"[Job {job_id}] Error: {e}", flush=True)
                log_workflow_end(job_id, started_at, "failed")
                import traceback
                append_job_log(job_id, traceback.format_exc())
                traceback.print_exc()
                sys.stdout.flush()
        finally:
            job_cancel_events.pop(job_id, None)
            persist_job(job_id)

    waiting_books.append((job_id, run_job))
    first = not worker_running
    if first:
        worker_running = True
        threading.Thread(target=queue_worker, daemon=True, name="book-queue").start()
    return jsonify(job_id=job_id, status="started" if first else "queued", queue_position=None if first else len(waiting_books))


@app.route("/api/crawl/<job_id>/retry", methods=["POST"])
def retry_failed_chapters(job_id):
    if job_id not in jobs:
        return jsonify({"error": "Job not found"}), 404
    job = jobs[job_id]
    if job.get("merged_draft"):
        return jsonify(error="Chọn Cập nhật chương mới để tải lại chương thiếu và giữ bản chỉnh sửa."), 409
    params = job_parameters.get(job_id)
    if not params:
        return jsonify({"error": "Retry data is no longer available for this job"}), 400
    if job["status"] in {"queued", "running", "cancelling", "exporting"}:
        return jsonify({"error": "This job is still running"}), 400
    if any(
        jdata.get("status") in {"queued", "running", "cancelling", "exporting"}
        for jid, jdata in jobs.items()
        if jid != job_id
    ):
        return jsonify({"error": "Another job is already running. Please wait for it to finish."}), 400

    data = request.json or {}
    requested_urls = set(data.get("urls", []))
    queue = job.get("retry_queue", [])
    targets = [chapter for chapter in queue if not requested_urls or chapter["url"] in requested_urls]
    if not targets:
        return jsonify({"error": "No queued chapters match the retry request"}), 400
    restore_chapter_results(job_id)

    remaining = [chapter for chapter in queue if chapter not in targets]
    cancel_event = threading.Event()
    job_cancel_events[job_id] = cancel_event
    job.update({
        "status": "running",
        "progress": 0,
        "total": len(targets),
        "current": "Retrying queued chapters",
        "completed": 0,
        "skipped": 0,
        "failed": 0,
        "cancel_requested": False,
    })
    append_job_log(job_id, f"START retry targets={len(targets)}")

    def run_retry():
        started_at = log_workflow_start(job_id, f"retry of {len(targets)} queued chapters")
        try:
            print(f"[Job {job_id}] Retrying {len(targets)} queued chapters", flush=True)
            recovered, still_failed = retry_queued_chapters(
                targets, params["content_selector"], params["delay"], params["requires_js"],
                cookies=params["cookies"], cdp_url=params["cdp_url"],
                title_selector=params.get("title_selector", ""),
                exclude_selectors=params.get("exclude_selectors", []),
                cancel_event=cancel_event,
                accepted_chapters=job_chapters[job_id].values(),
            )
            job_chapters[job_id].update(recovered)
            for index, result in recovered.items():
                save_chapter_checkpoint(job_id, index, result, params.get("exclude_selectors", []))
            for failed in still_failed:
                save_skipped_checkpoint(job_id, failed)
            job["completed"] = len(recovered)
            job["skipped"] = len(still_failed)
            job["progress"] = len(targets)
            job["current"] = "Retry complete"
            job["retry_queue"] = remaining + still_failed
            job["skipped_chapters"] = job["retry_queue"]
            job["checkpoint_count"] = len(checkpoint_items(job_id))
            append_job_log(
                job_id,
                f"RETRY_RESULT recovered={len(recovered)} still_failed={len(still_failed)}",
            )
            for failed in still_failed:
                append_job_log(
                    job_id,
                    f"STILL_FAILED name={failed.get('name', '')} url={failed.get('url', '')} "
                    f"reason={failed.get('reason', '')}",
                )

            if cancel_event.is_set():
                processed_indexes = set(recovered) | {
                    failed.get("index") for failed in still_failed
                }
                pending = [chapter for chapter in targets if chapter.get("index") not in processed_indexes]
                job["retry_queue"] = remaining + pending + still_failed
                job["skipped_chapters"] = job["retry_queue"]
                job["status"] = "cancelled"
                job["current"] = "Cancelled"
                job["progress"] = len(processed_indexes)
                append_job_log(job_id, "CANCELLED retry")
                log_workflow_end(job_id, started_at, "cancelled")
                return

            ordered_chapters = [job_chapters[job_id][index] for index in sorted(job_chapters[job_id])]
            if not ordered_chapters:
                raise RuntimeError("No valid chapters are available to create an EPUB")
            book_title = params.get("book_title") or ordered_chapters[0][3]
            create_output_multi(
                book_title,
                [(name, content, url) for name, content, url, _ in ordered_chapters],
                job["output"],
                job["format"],
                params.get("exclude_selectors", []),
                book_info=job.get("config"),
            )
            job["status"] = "done"
            append_job_log(job_id, f"DONE retry output={job['output']}")
            log_workflow_end(job_id, started_at, "completed")
        except Exception as e:
            if cancel_event.is_set():
                job["status"] = "cancelled"
                job["current"] = "Cancelled"
                append_job_log(job_id, "CANCELLED retry")
                log_workflow_end(job_id, started_at, "cancelled")
            else:
                job["status"] = f"error: {e}"
                append_job_log(job_id, f"ERROR retry {e}")
                print(f"[Job {job_id}] Retry error: {e}", flush=True)
                log_workflow_end(job_id, started_at, "failed")
                import traceback
                append_job_log(job_id, traceback.format_exc())
                traceback.print_exc()
        finally:
            job_cancel_events.pop(job_id, None)
            persist_job(job_id)

    threading.Thread(target=run_retry, daemon=True).start()
    return jsonify({"job_id": job_id, "status": "started"})


@app.route("/api/chapter", methods=["POST"])
def start_current_chapter():
    data = request.json or {}
    site = data.get("site", "")
    url = data.get("url", "")
    book_title = str(data.get("book_title") or "").strip()
    output_format = data.get("output_format", "epub").lower()
    test_only = bool(data.get("test_only", False))

    if not url:
        return jsonify({"error": "Missing 'url'"}), 400
    if output_format not in OUTPUT_FORMATS:
        return jsonify({"error": "Unsupported output format"}), 400
    if not site:
        return jsonify({"error": "Missing site configuration"}), 400

    running_jobs = [
        jid for jid, jdata in jobs.items()
        if jdata.get("status") in {"queued", "running", "cancelling", "exporting"}
    ]
    if running_jobs and not test_only:
        return jsonify({"error": f"Job {running_jobs[0]} is already running. Please wait for it to finish."}), 400

    configs = load_configs()
    cfg = configs.get(site, {})
    if not cfg and not data.get("content_selector"):
        return jsonify({"error": f"Site config '{site}' not found. Pick content or create a config first."}), 400
    content_selector = str(
        data.get("content_selector") or cfg.get("content_selector") or "body"
    ).strip()
    title_selector = str(data.get("title_selector") or cfg.get("title_selector") or "").strip()
    requires_js = data.get("requires_js", cfg.get("requires_js", False))
    exclude_value = data["exclude_selectors"] if "exclude_selectors" in data else cfg.get("exclude_selectors", [])
    exclude_selectors = normalize_exclude_selectors(exclude_value)
    delay = data.get("delay", 2)
    cookies = data.get("cookies", "")
    cdp_url = data.get("cdp_url", "")
    if cdp_url:
        cdp_url = cdp_url.replace("localhost", "127.0.0.1")
        if not cdp_url.startswith(("http://", "https://")):
            cdp_url = "http://" + cdp_url

    source_url = url
    sample_name = "Test chapter"
    chapter_list_selector = str(
        data.get("chapter_list_selector") or cfg.get("chapter_list_selector") or ""
    ).strip()
    pagination_pattern = str(data.get("pagination_pattern") or cfg.get("pagination_pattern") or "").strip()
    if test_only:
        if not chapter_list_selector:
            return jsonify({"error": "Test Crawl needs a chapter list selector. Pick the chapter list first."}), 400
        try:
            list_html = fetch_page_html(
                source_url,
                use_js=requires_js,
                cdp_url=cdp_url,
                cookies=cookies,
            )
            sample_links = extract_chapter_links(
                list_html,
                source_url,
                chapter_list_selector,
            )
        except Exception as exc:
            return jsonify({"error": f"Could not discover a sample chapter: {exc}"}), 400
        if not sample_links:
            return jsonify({
                "error": "No chapter link was found on this page. Use the novel index page for Test Crawl, or use Crawl Current Chapter on a detail page.",
            }), 400
        url, sample_name = sample_links[0]

    job_id = str(uuid.uuid4())[:8]
    output_file = str(OUTPUT_DIR / f"{job_id}.{output_format}")
    cancel_event = threading.Event()
    job_cancel_events[job_id] = cancel_event
    job_chapters[job_id] = {}
    jobs[job_id] = {
        "status": "running",
        "output": output_file,
        "test_only": test_only,
        "log_url": f"/api/crawl/{job_id}/log",
        "dashboard_url": f"/dashboard/{job_id}",
        "format": output_format,
        "progress": 0,
        "total": 1,
        "current": "Test Crawl" if test_only else "Current chapter",
        "config": {
            "url": url,
            "source_url": source_url if test_only else url,
            "site": site,
            "book_title": book_title,
            "author": str(data.get("author") or "").strip()[:200],
            "cover_url": str(data.get("cover_url") or "").strip()[:2048],
            "sample_chapter": sample_name if test_only else "",
            "chapter_list_selector": chapter_list_selector if test_only else "",
            "pagination_pattern": pagination_pattern if test_only else "",
            "content_selector": content_selector,
            "title_selector": title_selector,
            "exclude_selectors": exclude_selectors,
            "requires_js": requires_js,
        },
        "completed": 0,
        "skipped": 0,
        "failed": 0,
        "cancel_requested": False,
        "checkpoint_count": 0,
        "skipped_chapters": [],
    }
    append_job_log(
        job_id,
        f"START {'test-crawl' if test_only else 'current-chapter'} url={url} "
        f"source={source_url if test_only else url} site={site} format={output_format} "
        f"requires_js={requires_js} content_selector={content_selector} "
        f"title_selector={title_selector or '<auto>'} book={book_title or '<auto>'}",
    )

    def run_job():
        started_at = log_workflow_start(job_id, "current-chapter crawl")
        try:
            print(f"[Job {job_id}] Crawling {'test chapter' if test_only else 'current chapter'}: {url}", flush=True)
            result = crawl_current_chapter(
                url, content_selector, output_file, delay=delay, use_js=requires_js,
                cookies=cookies, cdp_url=cdp_url, output_format=output_format,
                exclude_selectors=exclude_selectors, title_selector=title_selector,
                book_title=book_title,
                book_info=jobs[job_id]["config"],
                write_output=not test_only, cancel_event=cancel_event,
            )
            job_chapters[job_id][0] = result
            save_chapter_checkpoint(job_id, 0, result, exclude_selectors)
            jobs[job_id]["checkpoint_count"] = len(checkpoint_items(job_id))
            jobs[job_id]["progress"] = 1
            jobs[job_id]["completed"] = 1
            jobs[job_id]["status"] = "done"
            done_message = "test crawl" if test_only else f"output={output_file}"
            print_message = "Test preview ready" if test_only else f"Saved to: {output_file}"
            append_job_log(job_id, f"DONE {done_message}")
            print(f"[Job {job_id}] Done! {print_message}", flush=True)
            log_workflow_end(job_id, started_at, "completed")
        except Exception as e:
            if cancel_event.is_set():
                jobs[job_id]["status"] = "cancelled"
                jobs[job_id]["current"] = "Cancelled"
                append_job_log(job_id, "CANCELLED")
                log_workflow_end(job_id, started_at, "cancelled")
            else:
                if test_only:
                    failed_checkpoint = {
                        "index": 0,
                        "name": "Test chapter",
                        "url": url,
                        "reason": str(e),
                    }
                    save_skipped_checkpoint(job_id, failed_checkpoint)
                    jobs[job_id]["skipped"] = 1
                    jobs[job_id]["checkpoint_count"] += 1
                jobs[job_id]["status"] = f"error: {e}"
                append_job_log(job_id, f"ERROR {e}")
                print(f"[Job {job_id}] Error: {e}", flush=True)
                log_workflow_end(job_id, started_at, "failed")
                import traceback
                append_job_log(job_id, traceback.format_exc())
                traceback.print_exc()
        finally:
            job_cancel_events.pop(job_id, None)
            persist_job(job_id)

    threading.Thread(target=run_job, daemon=True).start()
    return jsonify({"job_id": job_id, "status": "started"})


@app.route("/api/crawl/<job_id>", methods=["GET"])
def crawl_status(job_id):
    if job_id not in jobs:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job_view(job_id))


def job_view(job_id):
    draft = draft_info(globals(), job_id)
    has_draft = draft is not None
    draft_error = draft["error"] if draft else None
    file_exists = Path(jobs[job_id]["output"]).is_file()
    has_output = (not draft_error) and (file_exists or has_draft)
    return {
        **jobs[job_id],
        **actions(job_id),
        "has_output": has_output,
        "has_draft": has_draft,
        "draft_revision": draft["revision"] if draft else None,
        "draft_title": draft["title"] if draft else None,
        "draft_error": draft_error,
        "reading_format": "epub" if has_draft else jobs[job_id].get("format"),
    }


@app.get("/api/crawl/<job_id>/events")
def crawl_events(job_id):
    if job_id not in jobs:
        abort(404)

    def events():
        previous = None
        heartbeat = time.monotonic()
        while job_id in jobs:
            view = job_view(job_id)
            data = json.dumps(view, ensure_ascii=False)
            if data != previous:
                yield f"data: {data}\n\n"
                previous = data
                heartbeat = time.monotonic()
            elif time.monotonic() - heartbeat >= 15:
                yield ": alive\n\n"
                heartbeat = time.monotonic()
            if view["status"] not in {"queued", "running", "exporting", "cancelling"}:
                return
            time.sleep(.75)

    return Response(events(), mimetype="text/event-stream", headers={"Cache-Control": "no-store"})


@app.get("/<name>")
def frontend_asset(name):
    if name not in {f"{page}.{ext}" for page in ("library", "dashboard", "reader") for ext in ("js", "css")}:
        abort(404)
    return send_file(BASE_DIR / name)


@app.route("/api/crawl/<job_id>/cancel", methods=["POST"])
def cancel_crawl(job_id):
    with queue_lock:
        return cancel_job(job_id)


def cancel_job(job_id):
    if job_id not in jobs:
        return jsonify({"error": "Job not found"}), 404
    job = jobs[job_id]
    if job.get("status") == "queued":
        waiting_books[:] = [item for item in waiting_books if item[0] != job_id]
        job.update(status="cancelled", cancel_requested=True)
        job_cancel_events.pop(job_id, None)
        append_job_log(job_id, "CANCEL queued")
        return jsonify(job_id=job_id, status="cancelled")
    if job.get("status") in {"cancelled", "cancelling"}:
        return jsonify({"job_id": job_id, "status": job.get("status")})
    if job.get("status") != "running":
        return jsonify({"error": f"Job is not running: {job.get('status')}"}), 400
    event = job_cancel_events.get(job_id)
    if not event:
        return jsonify({"error": "Cancel handle not found"}), 409
    event.set()
    job["cancel_requested"] = True
    job["status"] = "cancelling"
    job["current"] = "Cancelling..."
    append_job_log(job_id, "CANCEL requested")
    return jsonify({"job_id": job_id, "status": "cancelling"})


@app.route("/api/crawl/<job_id>/log", methods=["GET"])
def crawl_log(job_id):
    if Path(job_id).name != job_id:
        return jsonify({"error": "Invalid job id"}), 400
    path = LOG_DIR / f"{job_id}.log"
    if not path.is_file():
        return jsonify({"error": "Log not found"}), 404
    return send_file(path, mimetype="text/plain", as_attachment=False, download_name=f"{job_id}.log")


@app.route("/api/crawl/<job_id>/chapters", methods=["GET"])
def crawl_chapters(job_id):
    if Path(job_id).name != job_id:
        return jsonify({"error": "Invalid job id"}), 400
    if job_id not in jobs and not (CHECKPOINT_DIR / job_id).is_dir():
        return jsonify({"error": "Job not found"}), 404
    if is_file_book(job_id):
        try:
            items = epub_quality(reading_output(job_id))
        except EditorError as exc:
            return jsonify({"total": 0, "items": [], "draft_error": str(exc)})
    elif jobs.get(job_id, {}).get("status") == "running" and jobs[job_id].get("operation"):
        after = request.args.get("after", default=-1, type=int)
        items = history.chapters(job_id, after)
        return jsonify(total=len(items), items=items, incremental=after >= 0)
    else:
        items = checkpoint_items(job_id)
        if jobs.get(job_id, {}).get("status") not in {"queued", "running"}:
            directory = CHECKPOINT_DIR / job_id
            for index, item in enumerate(items):
                if item.get("status") == "success" and not (directory / f"{item['index']:06d}.html").is_file():
                    items[index] = dict(item, status="skipped", flags=["missing"], needs_review=True,
                                        error="Thiếu tệp nội dung đã lưu.")
    return jsonify({"total": len(items), "items": items})


def is_file_book(job_id):
    job = jobs.get(job_id, {})
    return bool(saved_draft(globals(), job_id)) or job.get("status") == "done" and (job.get("source_job_id") or job.get("imported"))


def reading_output(job_id):
    return reading_path(globals(), job_id, lambda: output_path(job_id))


@app.route("/api/crawl/<job_id>/chapters/<int:index>", methods=["GET"])
def crawl_chapter_checkpoint(job_id, index):
    if Path(job_id).name != job_id or index < 0:
        return jsonify({"error": "Invalid checkpoint"}), 400
    if is_file_book(job_id):
        path = reading_output(job_id)
        rows = epub_quality(path)
        if index >= len(rows):
            abort(404)
        data = epub_chapter(path, index, f"/api/crawl/{job_id}/epub/images/")
        return jsonify(chapter=rows[index], content_html=data["content_html"])
    directory = CHECKPOINT_DIR / job_id
    metadata_path = directory / f"{index:06d}.json"
    if not metadata_path.is_file():
        return jsonify({"error": "Chapter checkpoint not found"}), 404
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return jsonify({"error": f"Could not read checkpoint: {exc}"}), 500
    content = ""
    if metadata.get("status") == "success":
        content_path = directory / f"{index:06d}.html"
        try:
            content = content_path.read_text(encoding="utf-8")
        except OSError as exc:
            return jsonify({"error": f"Could not read chapter content: {exc}"}), 500
    return jsonify({"chapter": metadata, "content_html": content})


@app.get("/favicon.png")
def app_icon():
    return send_file(BASE_DIR / "extension" / "icon128.png", mimetype="image/png")


@app.route("/dashboard/<job_id>", methods=["GET"])
def crawl_dashboard(job_id):
    if Path(job_id).name != job_id:
        return jsonify({"error": "Invalid job id"}), 400
    return send_file(BASE_DIR / "dashboard.html")


@app.route("/")
@app.route("/dashboard")
@app.route("/dashboard/")
def library_page():
    return send_file(BASE_DIR / "library.html")


@app.route("/reader/<job_id>")
def reader_page(job_id):
    if job_id not in jobs:
        abort(404)
    return send_file(BASE_DIR / "reader.html")


def output_path(job_id):
    job = jobs.get(job_id)
    if not job:
        abort(404)
    path = Path(job["output"]).resolve()
    if path.parent != OUTPUT_DIR.resolve() or not path.is_file():
        abort(404)
    return path


@app.route("/api/jobs")
def list_jobs():
    search = request.args.get("q", "").casefold()
    status = request.args.get("status", "")
    try:
        page = max(0, int(request.args.get("page", 0)))
    except ValueError:
        return jsonify({"error": "Trang không hợp lệ"}), 400
    items = []
    for job_id, job in list(jobs.items()):
        draft = draft_info(globals(), job_id)
        title = (draft["title"] if draft and draft["title"].strip() else None) or job.get("config", {}).get("book_title") or f"Lượt tải {job_id}"
        if search not in (title + " " + job_id + " " + job.get("config", {}).get("site", "")).casefold():
            continue
        if status and (("error" if job["status"].startswith("error") else job["status"]) != status):
            continue
        has_output = (not draft["error"]) if draft else Path(job["output"]).is_file()
        items.append({key: job.get(key) for key in (
            "status", "created_at", "updated_at", "total", "progress", "completed", "skipped", "test_only", "format"
        )} | {"id": job_id, "title": title, "has_output": has_output})
    items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return jsonify({"total": len(items), "items": items[page * 50:(page + 1) * 50]})


@app.route("/api/books")
def list_books():
    try:
        page = max(0, int(request.args.get("page", 0)))
    except ValueError:
        return jsonify({"error": "Trang không hợp lệ"}), 400
    search = request.args.get("q", "").casefold()
    status = request.args.get("status", "")
    books = []
    for book in group_books(jobs, draft_status=lambda jid: draft_info(globals(), jid)):
        if search not in (book["title"] + " " + book["site"] + " " + book["source_url"]).casefold():
            continue
        category = "sample" if book["test_only"] else "error" if (book["status"] or "").startswith("error") else book["status"]
        if status and status != category:
            continue
        book.update(actions(book["job_id"]))
        books.append(book)
    return jsonify({"total": len(books), "items": books[page * 50:(page + 1) * 50]})


@app.route("/api/crawl/<job_id>/export", methods=["POST"])
def export_saved_chapters(job_id):
    if job_id not in jobs:
        abort(404)
    if jobs[job_id].get("merged_draft") or saved_draft(globals(), job_id):
        return jsonify(error="Mở Chỉnh sửa sách để xuất lại EPUB có các thay đổi của bạn."), 409
    if any(job.get("status") in {"queued", "running", "cancelling", "exporting"} for job in jobs.values()):
        return jsonify({"error": "Hãy đợi lượt tải hoặc xuất sách hiện tại hoàn tất."}), 409
    restore_chapter_results(job_id)
    chapters = [job_chapters[job_id][key] for key in sorted(job_chapters[job_id])]
    if not chapters:
        return jsonify({"error": "Chưa có chương đã lưu để xuất sách."}), 400
    job = jobs[job_id]
    job["status"] = "exporting"
    job["test_only"] = False
    append_job_log(job_id, f"START export saved={len(chapters)}")
    def run_export():
        try:
            create_output_multi(
                job.get("config", {}).get("book_title") or chapters[0][3],
                [(name, content, url) for name, content, url, _ in chapters],
                str(OUTPUT_DIR / f"{job_id}.{job.get('format', 'epub')}"),
                job.get("format", "epub"), job.get("config", {}).get("exclude_selectors", []),
                book_info=job.get("config"),
            )
            job["output"] = str(OUTPUT_DIR / f"{job_id}.{job.get('format', 'epub')}")
            job["completed"] = len(chapters)
            job["status"] = "done"
            append_job_log(job_id, "DONE export")
        except Exception as exc:
            job["status"] = f"error: {exc}"
            append_job_log(job_id, f"ERROR export {exc}")
    threading.Thread(target=run_export, daemon=True).start()
    return jsonify({"status": "exporting"})


@app.route("/api/crawl/<job_id>/epub")
def read_epub_index(job_id):
    path = reading_output(job_id)
    if path.suffix != ".epub":
        return jsonify({"error": "Lượt tải này không xuất định dạng EPUB."}), 400
    try:
        data = epub_spine(path)
        response = jsonify({"title": data["title"], "revision": path.name, "chapters": [
            {"index": index, "title": item["title"]} for index, item in enumerate(data["chapters"])
        ]})
        response.headers["Cache-Control"] = "no-store"
        return response
    except Exception as exc:
        return jsonify({"error": f"Không đọc được EPUB: {exc}"}), 400


@app.route("/api/crawl/<job_id>/epub/chapters/<int:index>")
def read_epub_chapter(job_id, index):
    path = reading_output(job_id)
    try:
        response = jsonify(epub_chapter(path, index, f"/api/crawl/{job_id}/epub/images/"))
        response.headers["Cache-Control"] = "no-store"
        return response
    except Exception as exc:
        return jsonify({"error": f"Không đọc được mục EPUB: {exc}"}), 400


@app.route("/api/crawl/<job_id>/epub/images/<path:name>")
def read_epub_image(job_id, name):
    path = reading_output(job_id)
    try:
        data, media = image_asset(path, name)
    except Exception:
        abort(404)
    response = send_file(BytesIO(data), mimetype=media)
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.route("/api/download/<job_id>", methods=["GET"])
def download_epub(job_id):
    if job_id not in jobs:
        return jsonify({"error": "Job not found"}), 404
    job = jobs[job_id]
    path = reading_output(job_id)
    response = send_file(path, as_attachment=True, download_name=f"{job_id}{path.suffix}", max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/api/extract", methods=["POST"])
def test_extract():
    data = request.json or {}
    url = data.get("url", "")
    selector = data.get("selector", "body")
    use_js = data.get("requires_js", False)
    delay = data.get("delay", 0)
    exclude_selectors = normalize_exclude_selectors(data.get("exclude_selectors"))

    if not url:
        return jsonify({"error": "Missing 'url'"}), 400

    try:
        html = fetch_page_html(url, delay=delay, use_js=use_js)
        title, content = extract_content(html, selector, url, exclude_selectors)
        preview = content[:500] + "..." if len(content) > 500 else content
        return jsonify({"title": title, "content_length": len(content), "preview": preview})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@single_tab
def fetch_rendered_preview(url, content_selector, title_selector, exclude_selectors, cookies, cdp_url):
    from playwright.sync_api import Error as PlaywrightError, sync_playwright

    with sync_playwright() as playwright:
        connected = False
        browser = None
        if cdp_url:
            try:
                browser = playwright.chromium.connect_over_cdp(cdp_url, timeout=3000)
                connected = True
            except PlaywrightError:
                pass
        if browser is None:
            browser = playwright.chromium.launch(headless=True, **browser_options())
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        try:
            if cookies:
                context.add_cookies(parse_cookies(cookies, url))
            page = context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                ready, reason, _, _ = wait_for_valid_page_content(page, content_selector, [], timeout_ms=12000)
                if not ready:
                    raise RuntimeError(f"Rendered chapter content could not be verified: {reason}")
                title, content = extract_page_content(page, content_selector, url, title_selector, exclude_selectors)
                return page.content(), title, content, cdp_url if connected else ""
            finally:
                page.close()
        finally:
            if not connected:
                browser.close()


@app.route("/api/preview", methods=["POST"])
def preview_crawl():
    data = request.json or {}
    index_url = str(data.get("url", "")).strip()
    chapter_selector = str(data.get("chapter_list_selector", "")).strip()
    content_selector = str(data.get("content_selector", "")).strip()
    if not index_url or not chapter_selector or not content_selector:
        return jsonify({"error": "URL, chapter list selector and content selector are required"}), 400

    requires_js = bool(data.get("requires_js", False))
    cookies = data.get("cookies", "")
    cdp_url = data.get("cdp_url", "") or None
    title_selector = str(data.get("title_selector", "") or "").strip()
    exclude_selectors = normalize_exclude_selectors(data.get("exclude_selectors"))
    pagination_pattern = str(data.get("pagination_pattern", "")).strip()
    try:
        max_pages = max(0, int(data.get("max_pages", 0) or 0))
    except (TypeError, ValueError):
        return jsonify({"error": "max_pages must be a non-negative integer"}), 400
    try:
        pagination = {}
        pages = get_all_pagination_pages(
            index_url,
            use_js=requires_js,
            max_pages=max_pages,
            chapter_list_selector=chapter_selector,
            cookies=cookies,
            pagination_pattern=pagination_pattern,
            pagination_status=pagination,
        )
        chapters = []
        chapters_by_page = []
        seen_urls = set()
        raw_chapter_count = 0
        selected_dom_link_count = 0
        selected_urls = []
        story_title = ""
        for page_url, html in pages:
            page_soup = BeautifulSoup(html, "lxml")
            if not story_title:
                metadata = page_soup.select_one('meta[property="og:title"]')
                heading = page_soup.select_one("main h1, article h1, h1")
                story_title = normalize_content_text(
                    (metadata.get("content", "") if metadata else "")
                    or (heading.get_text(" ", strip=True) if heading else "")
                    or (page_soup.title.get_text(" ", strip=True) if page_soup.title else "")
                )[:160]
            try:
                selected_links = select_chapter_link_elements(page_soup, chapter_selector)
                selected_dom_link_count += len(selected_links)
                selected_urls.extend(
                    urljoin(page_url, link.get("href", ""))
                    for link in selected_links
                )
            except Exception as exc:
                return jsonify({
                    "valid": False,
                    "errors": [f"Invalid chapter selector: {exc}"],
                    "warnings": [],
                    "samples": [],
                })
            page_chapters = extract_chapter_links(html, page_url, chapter_selector)
            raw_chapter_count += len(page_chapters)
            page_indexes = []
            for chapter_url, chapter_name in page_chapters:
                if chapter_url not in seen_urls:
                    seen_urls.add(chapter_url)
                    page_indexes.append(len(chapters))
                    chapters.append((chapter_url, chapter_name))
            chapters_by_page.append(page_indexes)

        warnings = []
        errors = []
        duplicate_link_count = max(0, len(selected_urls) - len(set(selected_urls)))
        if duplicate_link_count or raw_chapter_count > len(chapters):
            warnings.append(
                f"Repeated chapter links detected ({len(selected_urls)} DOM links, {len(chapters)} unique URLs)."
            )
        if selected_dom_link_count != raw_chapter_count:
            warnings.append(
                f"Chapter selector matched {selected_dom_link_count} DOM links; {raw_chapter_count} passed chapter-link validation."
            )
        if pagination_pattern and "{n}" in pagination_pattern:
            first_page_pattern = pagination_pattern.replace("{n}", "1")
            if any(first_page_pattern in chapter_url for chapter_url, _ in chapters):
                warnings.append(
                    "Pagination pattern looks like a chapter URL. Leave it blank when all chapters are on the current index page."
                )
        elif pagination_pattern:
            warnings.append("Pagination pattern has no {n} placeholder; verify it is a list-page pattern.")
        if not chapters:
            errors.append("No chapter links found for preview.")

        populated_pages = [(step, indexes) for step, indexes in enumerate(chapters_by_page, start=1) if indexes]
        if len(populated_pages) >= 3:
            first, middle, last = populated_pages[0], populated_pages[len(populated_pages) // 2], populated_pages[-1]
            sample_indexes = [(first[0], first[1][0]), (middle[0], middle[1][len(middle[1]) // 2]),
                              (last[0], last[1][-1])]
        else:
            sample_indexes = [(step, indexes[0]) for step, indexes in populated_pages]
            if populated_pages:
                last_step, last_indexes = populated_pages[-1]
                if len(last_indexes) > 1:
                    sample_indexes.append((last_step, last_indexes[-1]))
            if len(populated_pages) == 1 and len(chapters) >= 3:
                sample_indexes.insert(1, (populated_pages[0][0], len(chapters) // 2))
        samples = []
        content_match_count = 0
        content_sample_matches = 0
        title_match_count = 0
        title_sample_matches = 0
        image_count = 0
        preview_cdp_url = cdp_url or ""
        exclude_match_counts = {selector: 0 for selector in exclude_selectors}
        for list_step, index in sample_indexes:
            chapter_url, chapter_name = chapters[index]
            rendered = None
            try:
                if not requires_js:
                    try:
                        html = fetch_page_html(chapter_url, cookies=cookies)
                    except Exception:
                        html = ""
                    if not html or len(selected_content_text(html, content_selector)) < 100:
                        rendered = fetch_rendered_preview(
                            chapter_url, content_selector, title_selector, exclude_selectors, cookies, preview_cdp_url
                        )
                        requires_js = True
                        warnings.append("The chapter needed JavaScript rendering. Crawl will use the browser.")
                else:
                    rendered = fetch_rendered_preview(
                        chapter_url, content_selector, title_selector, exclude_selectors, cookies, preview_cdp_url
                    )
                if rendered:
                    html, _, _, preview_cdp_url = rendered
            except Exception as exc:
                errors.append(f"Could not load sample {chapter_name}: {exc}")
                continue
            sample_soup = BeautifulSoup(html, "lxml")
            try:
                sample_content_matches = len(sample_soup.select(content_selector))
            except Exception as exc:
                errors.append(f"Invalid content selector: {exc}")
                sample_content_matches = 0
            content_match_count += sample_content_matches
            content_sample_matches += bool(sample_content_matches)
            if not sample_content_matches:
                errors.append(f"Content selector matched 0 elements in {chapter_name}.")
            if title_selector:
                try:
                    sample_title_matches = len(sample_soup.select(title_selector))
                except Exception as exc:
                    errors.append(f"Invalid title selector: {exc}")
                    sample_title_matches = 0
                title_match_count += sample_title_matches
                title_sample_matches += bool(sample_title_matches)
                if not sample_title_matches:
                    errors.append(f"Title selector matched 0 elements in {chapter_name}.")
            for selector in exclude_selectors:
                try:
                    exclude_match_counts[selector] += len(sample_soup.select(selector))
                except Exception as exc:
                    errors.append(f"Invalid exclude selector '{selector}': {exc}")
            if rendered:
                _, title, content, _ = rendered
            else:
                title, content = extract_content(html, content_selector, chapter_url, exclude_selectors, title_selector)
            soup = BeautifulSoup(content, "lxml")
            text_content = normalize_content_text(soup.get_text(" ", strip=True))
            image_count += len(soup.select("img"))
            samples.append({
                "list_step": list_step,
                "url": chapter_url,
                "name": chapter_name,
                "title": title,
                "content_match_count": sample_content_matches,
                "title_match_count": sample_title_matches if title_selector else None,
                "content_length": len(text_content),
                "image_count": len(soup.select("img")),
                "preview": text_content[:240],
                "end_preview": text_content[-240:] if len(text_content) > 240 else "",
            })
            if len(text_content) < 100:
                errors.append(f"Sample {chapter_name} has too little extracted text ({len(text_content)} characters).")
        if exclude_selectors:
            missing_excludes = [selector for selector, count in exclude_match_counts.items() if count == 0]
            if missing_excludes:
                warnings.append(f"Exclude selectors matched 0 sample DOM nodes: {', '.join(missing_excludes)}")
        if len({_url_pattern(chapter_url) for chapter_url, _ in chapters}) > 1:
            warnings.append("Multiple chapter URL patterns detected; verify normal and extra chapters are included.")
        if exclude_selectors and not any(exclude_match_counts.values()):
            warnings.append("No exclude DOM matched in the sampled chapters.")
        valid = not errors
        token = None
        if valid and chapters:
            settings = (index_url, chapter_selector, content_selector, title_selector,
                        tuple(exclude_selectors), pagination_pattern, max_pages)
            token = save_scan_plan(settings, chapters, pagination, requires_js, preview_cdp_url)
        numbers = []
        for _, name in chapters:
            match = re.match(r"^\s*(?:chương|chapter)\s+(\d+)\b", name, re.IGNORECASE)
            if match:
                numbers.append(int(match.group(1)))
        gaps = []
        if len(numbers) >= 3 and numbers == sorted(set(numbers)):
            gaps = [[first + 1, second - 1] for first, second in zip(numbers, numbers[1:]) if second > first + 1][:20]
        return jsonify({
            "valid": valid,
            "scan_token": token,
            "pagination": pagination,
            "story_title": story_title,
            "first_chapter": chapters[0][1] if chapters else "",
            "last_chapter": chapters[-1][1] if chapters else "",
            "chapters": [{"url": url, "name": name} for url, name in chapters],
            "possible_gaps": gaps,
            "errors": errors,
            "total_chapters": len(chapters),
            "raw_link_count": raw_chapter_count,
            "selected_dom_link_count": selected_dom_link_count,
            "unique_url_count": len(chapters),
            "duplicate_link_count": duplicate_link_count,
            "pattern_count": len({_url_pattern(chapter_url) for chapter_url, _ in chapters}),
            "patterns": sorted({_url_pattern(chapter_url) for chapter_url, _ in chapters})[:20],
            "pages_scanned": len(pages),
            "requires_js": requires_js,
            "cdp_url": preview_cdp_url,
            "content_match_count": content_match_count,
            "content_sample_matches": content_sample_matches,
            "title_match_count": title_match_count if title_selector else None,
            "title_sample_matches": title_sample_matches if title_selector else None,
            "exclude_match_count": sum(exclude_match_counts.values()),
            "exclude_match_counts": exclude_match_counts,
            "image_count": image_count,
            "warnings": warnings,
            "samples": samples,
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "application": "EpubCrawler"})


register_editor(app, globals())
register_import(app, globals())
register_setup(app, globals())
restore_history()


if __name__ == "__main__":
    print("EpubCrawler Server starting on http://localhost:5000")
    print("Trang quản lý: http://localhost:5000/dashboard")
    print("API endpoints:")
    print("  GET  /api/health")
    print("  GET  /api/configs")
    print("  GET  /api/configs/<site>")
    print("  POST /api/configs")
    print("  POST /api/detect")
    print("  POST /api/extract")
    print("  POST /api/crawl")
    print("  GET  /api/crawl/<job_id>")
    print("  GET  /api/download/<job_id>")
    app.run(host="127.0.0.1", port=5000, debug=False)
