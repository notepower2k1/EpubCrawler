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


def group_books(jobs, draft_status=None):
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
        drafts = {jid: draft_status(jid) for jid, _ in attempts} if draft_status else {}
        files = [(job_id, job) for job_id, job in actual if Path(job.get("output", "")).is_file() or drafts.get(job_id)]
        output_id, output = files[0] if files else (None, {})
        epub_id = next((job_id for job_id, job in files if drafts.get(job_id) or job.get("format") == "epub"), None)
        output_draft = drafts.get(output_id) if output_id else None
        active_draft = (drafts.get(epub_id) if epub_id else None) or output_draft or drafts.get(main_id)
        config = main.get("config", {})
        title = (active_draft["title"] if active_draft and active_draft["title"].strip() else None) or config.get("book_title") or config.get("site") or "Truyện chưa đặt tên"
        output_format = "epub" if output_draft else output.get("format")
        books.append({
            "id": hashlib.sha256(key.encode()).hexdigest()[:20],
            "title": title,
            "site": config.get("site", ""), "source_url": config.get("source_url") or config.get("url", ""),
            "job_id": main_id, "status": main.get("status"), "test_only": not bool(actual),
            "completed": main.get("completed", 0), "total": main.get("total", 0),
            "skipped": main.get("skipped", 0), "progress": main.get("progress", 0),
            "created_at": attempts[0][1].get("created_at", ""),
            "output_job_id": output_id, "output_format": output_format, "epub_job_id": epub_id,
            "has_draft": bool(active_draft),
            "draft_job_id": active_draft["job_id"] if active_draft else None,
            "draft_error": active_draft["error"] if active_draft else None,
            "cover_version": f"{active_draft['job_id']}-{active_draft['revision']}" if active_draft else "",
            "attempts": [{
                "id": job_id, "status": job.get("status"), "test_only": job.get("test_only", False),
                "created_at": job.get("created_at"), "completed": job.get("completed", 0),
            } for job_id, job in attempts],
        })
    return sorted(books, key=lambda item: item["created_at"], reverse=True)
