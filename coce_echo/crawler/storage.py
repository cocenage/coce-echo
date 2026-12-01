"""Append-only page snapshots and project-scoped scan state."""

import json
import sqlite3
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

SCHEMA = (
    """CREATE TABLE crawl_scans (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        site_url TEXT NOT NULL, settings TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued',
        created_at TEXT NOT NULL, finished_at TEXT,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        attempted INTEGER NOT NULL DEFAULT 0,
        notes TEXT NOT NULL DEFAULT '[]',
        UNIQUE(project_id, id)
    )""",
    "CREATE INDEX crawl_scans_project ON crawl_scans(project_id, id)",
    """CREATE TABLE crawl_pages (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL, scan_id INTEGER NOT NULL,
        url TEXT NOT NULL, final_url TEXT NOT NULL, page_key TEXT NOT NULL,
        depth INTEGER NOT NULL, status_code INTEGER,
        response_bytes INTEGER, elapsed_ms INTEGER, error TEXT NOT NULL, data TEXT NOT NULL,
        UNIQUE(scan_id, page_key),
        FOREIGN KEY(project_id, scan_id) REFERENCES crawl_scans(project_id, id) ON DELETE CASCADE
    )""",
)


@dataclass(frozen=True)
class ScanSettings:
    max_pages: int = 50
    max_depth: int = 3
    delay: float = 1
    timeout: float = 15

    def __post_init__(self):
        if type(self.max_pages) is not int or not 1 <= self.max_pages <= 1000:
            raise ValueError("Лимит страниц должен быть от 1 до 1000.")
        if type(self.max_depth) is not int or not 0 <= self.max_depth <= 20:
            raise ValueError("Глубина должна быть от 0 до 20.")
        if not 0 <= self.delay <= 120 or not 1 <= self.timeout <= 120:
            raise ValueError("Проверьте задержку (0–120 с) и таймаут (1–120 с).")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_scan(db, project_id, url, settings: ScanSettings, *, commit=True) -> int:
    from .transport import checked_url

    url = checked_url(url)
    with (db if commit else nullcontext()):
        return db.execute(
            "INSERT INTO crawl_scans (project_id, site_url, settings, created_at) VALUES (?, ?, ?, ?)",
            (project_id, url, json.dumps(asdict(settings)), _now()),
        ).lastrowid


def _scan(row):
    return {**row, "settings": json.loads(row["settings"]), "notes": json.loads(row["notes"])}


def list_scans(db, project_id):
    return [_scan(row) for row in db.execute("SELECT * FROM crawl_scans WHERE project_id=? ORDER BY id DESC", (project_id,))]


def get_scan(db, project_id, scan_id):
    row = db.execute("SELECT * FROM crawl_scans WHERE project_id=? AND id=?", (project_id, scan_id)).fetchone()
    return _scan(row) if row else None


def begin_scan(db, project_id, scan_id):
    with db:
        return bool(db.execute(
            "UPDATE crawl_scans SET status='running' WHERE project_id=? AND id=? AND status='queued'",
            (project_id, scan_id),
        ).rowcount)


def cancel_scan(db, project_id, scan_id):
    with db:
        db.execute("""UPDATE crawl_scans SET cancel_requested=1, status='cancelled', finished_at=?
                      WHERE project_id=? AND id=? AND status IN ('queued','running')""",
                   (_now(), project_id, scan_id))


def update_progress(db, project_id, scan_id, attempted, notes):
    with db:
        db.execute("UPDATE crawl_scans SET attempted=?, notes=? WHERE project_id=? AND id=? AND status='running'",
                   (attempted, json.dumps(notes, ensure_ascii=False), project_id, scan_id))


def finish_scan(db, project_id, scan_id, status, notes):
    with db:
        db.execute(
            """UPDATE crawl_scans SET status=CASE WHEN cancel_requested THEN 'cancelled' ELSE ? END,
               notes=?, finished_at=? WHERE project_id=? AND id=? AND status IN ('queued','running')""",
            (status, json.dumps(notes, ensure_ascii=False), _now(), project_id, scan_id),
        )


def save_page(db, project_id, scan_id, page):
    columns = ("url", "final_url", "page_key", "depth", "status_code", "response_bytes", "elapsed_ms", "error")
    with db:
        db.execute(
            """INSERT INTO crawl_pages (project_id, scan_id, url, final_url, page_key, depth,
               status_code, response_bytes, elapsed_ms, error, data)
               SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
               WHERE NOT EXISTS (SELECT 1 FROM crawl_scans WHERE project_id=? AND id=? AND cancel_requested=1)
               ON CONFLICT(scan_id, page_key) DO NOTHING""",
            (project_id, scan_id, *(page[key] for key in columns), json.dumps(page["data"], ensure_ascii=False), project_id, scan_id),
        )


def list_pages(db: sqlite3.Connection, project_id, scan_id):
    return [{**row, "data": json.loads(row["data"])} for row in db.execute(
        "SELECT * FROM crawl_pages WHERE project_id=? AND scan_id=? ORDER BY id", (project_id, scan_id)
    )]
