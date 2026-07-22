import json
import logging
import os
import sys
import threading
import time
import uuid
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

log = logging.getLogger("werkzeug")
log.setLevel(logging.INFO)
log.disabled = False

from flask import Flask, jsonify, request, send_file
from flask_cors import CORS

from web_to_epub import (
    create_output_multi,
    crawl_current_chapter,
    crawl_mode,
    extract_chapter_links,
    extract_content,
    fetch_page_html,
    get_all_pagination_pages,
    retry_queued_chapters,
)

app = Flask(__name__)
CORS(app)

BASE_DIR = Path(__file__).parent
CONFIG_FILE = BASE_DIR / "sites_config.json"
OUTPUT_DIR = BASE_DIR / "output"
OUTPUT_DIR.mkdir(exist_ok=True)

jobs = {}
job_chapters = {}
job_parameters = {}
OUTPUT_FORMATS = {"epub", "html", "md", "txt"}


def load_configs() -> dict:
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_configs(configs: dict):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(configs, f, ensure_ascii=False, indent=2)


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
        "chapter_name_filter": data.get("chapter_name_filter", r"chương|chapter|\d+"),
        "pagination_pattern": data.get("pagination_pattern", "page={n}"),
        "requires_js": data.get("requires_js", False),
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


@app.route("/api/crawl", methods=["POST"])
def start_crawl():
    data = request.json
    site = data.get("site", "")
    url = data.get("url", "")
    output_format = data.get("output_format", "epub").lower()

    if not url:
        return jsonify({"error": "Missing 'url'"}), 400
    if output_format not in OUTPUT_FORMATS:
        return jsonify({"error": "Unsupported output format"}), 400

    # Check if any job is running
    running_jobs = [jid for jid, jdata in jobs.items() if jdata.get("status") == "running"]
    if running_jobs:
        return jsonify({"error": f"Job {running_jobs[0]} is already running. Please wait for it to finish."}), 400

    configs = load_configs()
    if site and site in configs:
        cfg = configs[site]
        content_selector = cfg.get("content_selector", "body")
        chapter_list_selector = cfg.get("chapter_list_selector", 'a[href*="chuong="]')
        requires_js = data.get("requires_js", cfg.get("requires_js", False))
        delay = data.get("delay", 2)
        max_pages = data.get("max_pages", 0)
        cookies = data.get("cookies", "")
        cdp_url = data.get("cdp_url", "")
        if cookies:
            cookie_count = len([c for c in cookies.split(";") if "=" in c])
            print(f"Received {cookie_count} cookies from extension")
        if cdp_url:
            cdp_url = cdp_url.replace("localhost", "127.0.0.1")
            if not cdp_url.startswith("http://") and not cdp_url.startswith("https://"):
                cdp_url = "http://" + cdp_url
            print(f"Using CDP: {cdp_url}")
    else:
        return jsonify({"error": f"Site config '{site}' not found. Please create config first."}), 400

    job_id = str(uuid.uuid4())[:8]
    output_file = str(OUTPUT_DIR / f"{job_id}.{output_format}")

    jobs[job_id] = {
        "status": "running",
        "output": output_file,
        "format": output_format,
        "progress": 0,
        "total": 0,
        "current": "",
        "completed": 0,
        "skipped": 0,
        "failed": 0,
        "skipped_chapters": [],
        "retry_queue": [],
    }
    job_chapters[job_id] = {}
    job_parameters[job_id] = {
        "content_selector": content_selector,
        "requires_js": requires_js,
        "delay": delay,
        "cookies": cookies,
        "cdp_url": cdp_url,
    }

    def run_job():
        try:
            print(f"\n[Job {job_id}] Starting crawl: {url}", flush=True)
            print(f"[Job {job_id}] Site: {site}, Max pages: {max_pages}", flush=True)
            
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

            def chapter_callback(index, result):
                job_chapters[job_id][index] = result
            
            skipped_chapters = crawl_mode(
                url, content_selector, output_file, delay, requires_js,
                max_pages=max_pages, chapter_list_selector=chapter_list_selector,
                cookies=cookies, cdp_url=cdp_url, progress_callback=progress_callback,
                chapter_callback=chapter_callback, output_format=output_format,
            )
            jobs[job_id]["skipped_chapters"] = skipped_chapters
            jobs[job_id]["retry_queue"] = skipped_chapters
            jobs[job_id]["status"] = "done"
            print(f"[Job {job_id}] Done! Saved to: {output_file}", flush=True)
        except Exception as e:
            jobs[job_id]["status"] = f"error: {e}"
            print(f"[Job {job_id}] Error: {e}", flush=True)
            import traceback
            traceback.print_exc()
            sys.stdout.flush()

    thread = threading.Thread(target=run_job, daemon=True)
    thread.start()

    return jsonify({"job_id": job_id, "status": "started"})


@app.route("/api/crawl/<job_id>/retry", methods=["POST"])
def retry_failed_chapters(job_id):
    if job_id not in jobs:
        return jsonify({"error": "Job not found"}), 404
    job = jobs[job_id]
    params = job_parameters.get(job_id)
    if not params:
        return jsonify({"error": "Retry data is no longer available for this job"}), 400
    if job["status"] == "running":
        return jsonify({"error": "This job is still running"}), 400
    if any(jdata.get("status") == "running" for jid, jdata in jobs.items() if jid != job_id):
        return jsonify({"error": "Another job is already running. Please wait for it to finish."}), 400

    data = request.json or {}
    requested_urls = set(data.get("urls", []))
    queue = job.get("retry_queue", [])
    targets = [chapter for chapter in queue if not requested_urls or chapter["url"] in requested_urls]
    if not targets:
        return jsonify({"error": "No queued chapters match the retry request"}), 400

    remaining = [chapter for chapter in queue if chapter not in targets]
    job.update({
        "status": "running",
        "progress": 0,
        "total": len(targets),
        "current": "Retrying queued chapters",
        "completed": 0,
        "skipped": 0,
        "failed": 0,
    })

    def run_retry():
        try:
            print(f"\n[Job {job_id}] Retrying {len(targets)} queued chapters", flush=True)
            recovered, still_failed = retry_queued_chapters(
                targets, params["content_selector"], params["delay"], params["requires_js"],
                cookies=params["cookies"], cdp_url=params["cdp_url"],
            )
            job_chapters[job_id].update(recovered)
            job["completed"] = len(recovered)
            job["skipped"] = len(still_failed)
            job["progress"] = len(targets)
            job["current"] = "Retry complete"
            job["retry_queue"] = remaining + still_failed
            job["skipped_chapters"] = job["retry_queue"]

            ordered_chapters = [job_chapters[job_id][index] for index in sorted(job_chapters[job_id])]
            if not ordered_chapters:
                raise RuntimeError("No valid chapters are available to create an EPUB")
            book_title = ordered_chapters[0][3]
            create_output_multi(book_title, [(name, content, url) for name, content, url, _ in ordered_chapters], job["output"], job["format"])
            job["status"] = "done"
        except Exception as e:
            job["status"] = f"error: {e}"
            print(f"[Job {job_id}] Retry error: {e}", flush=True)
            import traceback
            traceback.print_exc()

    threading.Thread(target=run_retry, daemon=True).start()
    return jsonify({"job_id": job_id, "status": "started"})


@app.route("/api/chapter", methods=["POST"])
def start_current_chapter():
    data = request.json or {}
    site = data.get("site", "")
    url = data.get("url", "")
    output_format = data.get("output_format", "epub").lower()

    if not url:
        return jsonify({"error": "Missing 'url'"}), 400
    if output_format not in OUTPUT_FORMATS:
        return jsonify({"error": "Unsupported output format"}), 400
    if not site:
        return jsonify({"error": "Missing site configuration"}), 400

    running_jobs = [jid for jid, jdata in jobs.items() if jdata.get("status") == "running"]
    if running_jobs:
        return jsonify({"error": f"Job {running_jobs[0]} is already running. Please wait for it to finish."}), 400

    configs = load_configs()
    if site not in configs:
        return jsonify({"error": f"Site config '{site}' not found. Please create config first."}), 400

    cfg = configs[site]
    content_selector = cfg.get("content_selector", "body")
    requires_js = data.get("requires_js", cfg.get("requires_js", False))
    delay = data.get("delay", 2)
    cookies = data.get("cookies", "")
    cdp_url = data.get("cdp_url", "")
    if cdp_url:
        cdp_url = cdp_url.replace("localhost", "127.0.0.1")
        if not cdp_url.startswith(("http://", "https://")):
            cdp_url = "http://" + cdp_url

    job_id = str(uuid.uuid4())[:8]
    output_file = str(OUTPUT_DIR / f"{job_id}.{output_format}")
    jobs[job_id] = {
        "status": "running",
        "output": output_file,
        "format": output_format,
        "progress": 0,
        "total": 1,
        "current": "Current chapter",
        "completed": 0,
        "skipped": 0,
        "failed": 0,
        "skipped_chapters": [],
    }

    def run_job():
        try:
            print(f"\n[Job {job_id}] Crawling current chapter: {url}", flush=True)
            crawl_current_chapter(
                url, content_selector, output_file, delay=delay, use_js=requires_js,
                cookies=cookies, cdp_url=cdp_url, output_format=output_format,
            )
            jobs[job_id]["progress"] = 1
            jobs[job_id]["completed"] = 1
            jobs[job_id]["status"] = "done"
            print(f"[Job {job_id}] Done! Saved to: {output_file}", flush=True)
        except Exception as e:
            jobs[job_id]["status"] = f"error: {e}"
            print(f"[Job {job_id}] Error: {e}", flush=True)
            import traceback
            traceback.print_exc()

    threading.Thread(target=run_job, daemon=True).start()
    return jsonify({"job_id": job_id, "status": "started"})


@app.route("/api/crawl/<job_id>", methods=["GET"])
def crawl_status(job_id):
    if job_id not in jobs:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(jobs[job_id])


@app.route("/api/download/<job_id>", methods=["GET"])
def download_epub(job_id):
    if job_id not in jobs:
        return jsonify({"error": "Job not found"}), 404
    job = jobs[job_id]
    if job["status"] != "done":
        return jsonify({"error": f"Job not done: {job['status']}"}), 400
    return send_file(job["output"], as_attachment=True, download_name=f"{job_id}.{job.get('format', 'epub')}")


@app.route("/api/extract", methods=["POST"])
def test_extract():
    data = request.json
    url = data.get("url", "")
    selector = data.get("selector", "body")
    use_js = data.get("requires_js", False)
    delay = data.get("delay", 0)

    if not url:
        return jsonify({"error": "Missing 'url'"}), 400

    try:
        html = fetch_page_html(url, delay=delay, use_js=use_js)
        title, content = extract_content(html, selector, url)
        preview = content[:500] + "..." if len(content) > 500 else content
        return jsonify({"title": title, "content_length": len(content), "preview": preview})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    print("WebToEpub Server starting on http://localhost:5000")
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
    app.run(host="0.0.0.0", port=5000, debug=False)
