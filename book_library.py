"""Group crawl attempts by their source index, never by a potentially shared title."""
import hashlib
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def story_key(job_id, job):
    config = job.get("config", {})
    source = config.get("source_url") or config.get("url")
    if not source:
        return "unknown:" + job_id
    try:
        url = urlsplit(source)
        if url.scheme not in {"http", "https"} or not url.netloc:
            return "unknown:" + job_id
        query = sorted((key, value) for key, value in parse_qsl(url.query, keep_blank_values=True)
                       if key.lower() not in {"page", "paged"})
        return urlunsplit((url.scheme.lower(), url.netloc.lower(), url.path.rstrip("/") or "/", urlencode(query), ""))
    except ValueError:
        return "unknown:" + job_id


def group_books(jobs):
    grouped = {}
    for job_id, job in list(jobs.items()):
        key = story_key(job_id, job)
        parent = job
        while key.startswith("unknown:") and parent.get("source_job_id") in jobs:
            parent_id = parent["source_job_id"]
            parent = jobs[parent_id]
            key = story_key(parent_id, parent)
        grouped.setdefault(key, []).append((job_id, job))
    books = []
    for key, attempts in grouped.items():
        attempts.sort(key=lambda pair: (pair[1].get("created_at") or "", pair[0]), reverse=True)
        actual = [pair for pair in attempts if not pair[1].get("test_only")]
        main_id, main = next((pair for pair in actual if pair[1].get("status") in {"queued", "running", "cancelling", "exporting"}),
                             actual[0] if actual else attempts[0])
        files = [(job_id, job) for job_id, job in actual if Path(job.get("output", "")).is_file()]
        output_id, output = files[0] if files else (None, {})
        epub_id = next((job_id for job_id, job in files if job.get("format") == "epub"), None)
        config = main.get("config", {})
        books.append({
            "id": hashlib.sha256(key.encode()).hexdigest()[:20],
            "title": config.get("book_title") or config.get("site") or "Truyện chưa đặt tên",
            "site": config.get("site", ""), "source_url": config.get("source_url") or config.get("url", ""),
            "job_id": main_id, "status": main.get("status"), "test_only": not bool(actual),
            "completed": main.get("completed", 0), "total": main.get("total", 0),
            "skipped": main.get("skipped", 0), "progress": main.get("progress", 0),
            "created_at": attempts[0][1].get("created_at", ""),
            "output_job_id": output_id, "output_format": output.get("format"), "epub_job_id": epub_id,
            "attempts": [{
                "id": job_id, "status": job.get("status"), "test_only": job.get("test_only", False),
                "created_at": job.get("created_at"), "completed": job.get("completed", 0),
            } for job_id, job in attempts],
        })
    return sorted(books, key=lambda item: item["created_at"], reverse=True)
