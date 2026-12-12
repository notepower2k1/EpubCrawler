"""Publish the saved draft for all reading and download views."""
import threading
from pathlib import Path

from book_editor import EditorConflict, EditorError, EditorStore

_lock = threading.RLock()


def saved_draft(state, job_id):
    checkpoint_dir = state.get("CHECKPOINT_DIR")
    if checkpoint_dir is None:
        return None
    visited = set()
    min_revision = 0
    while job_id in state["jobs"] and job_id not in visited:
        visited.add(job_id)
        job = state["jobs"][job_id]
        if job.get("status") in {"running", "queued", "exporting", "cancelling"}:
            return None
        root = checkpoint_dir.parent / "edits" / job_id
        if (root / "editor.sqlite3").is_file():
            store = EditorStore(root, job_id)
            if store.initialized():
                overview = store.overview()
                if overview["revision"] > min_revision:
                    return store
        if job.get("edited_revision") is not None:
            min_revision = max(min_revision, int(job["edited_revision"]))
        job_id = job.get("source_job_id")
    return None


def draft_info(state, job_id):
    store = saved_draft(state, job_id)
    if store is None:
        return None
    for attempt in range(2):
        overview = store.overview()
        revision = overview["revision"]
        error = None
        try:
            store.snapshot(revision)
        except EditorConflict:
            if attempt == 0:
                continue
            raise
        except EditorError as exc:
            error = str(exc)
        return {
            "job_id": store.directory.name,
            "revision": revision,
            "title": overview["metadata"].get("title", ""),
            "cover": overview["metadata"].get("cover"),
            "error": error,
        }


def draft_cover(state, job_id):
    store = saved_draft(state, job_id)
    if store is None:
        return (False, None)
    cover_id = store.overview()["metadata"].get("cover")
    if not cover_id:
        return (True, None)
    return (True, store.asset(cover_id))


def reading_path(state, job_id, fallback):
    store = saved_draft(state, job_id)
    if store is None:
        return fallback()
    with _lock:
        for attempt in range(2):
            overview = store.overview()
            revision = overview["revision"]
            output_dir = state["OUTPUT_DIR"]
            # Revision numbers are monotonic, including undo and redo.
            path = output_dir / f".draft-{store.directory.name}-{revision}.epub"
            if not path.is_file():
                try:
                    snapshot = store.snapshot(revision)
                except EditorConflict:
                    if attempt == 0:
                        continue
                    raise
                store.export_epub(snapshot, path)
                for old in output_dir.glob(f".draft-{store.directory.name}-*.epub"):
                    if old != path:
                        try:
                            old.unlink(missing_ok=True)
                        except OSError:
                            pass
            return Path(path)
