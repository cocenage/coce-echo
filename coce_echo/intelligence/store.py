import hashlib
import json
from uuid import uuid4

from coce_echo.crawler import storage as crawler
from coce_echo.discovery import profiles, registry
from coce_echo.semantic import storage as semantic
from coce_echo import research

from . import engine

SCHEMA = (
    """CREATE TABLE intelligence_audits (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, site_url TEXT NOT NULL,
        token TEXT NOT NULL UNIQUE, report TEXT NOT NULL, UNIQUE(project_id,id)
    )""",
    """CREATE TABLE intelligence_opportunities (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, audit_id INTEGER NOT NULL,
        payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', fingerprint TEXT NOT NULL,
        UNIQUE(project_id,audit_id,fingerprint),
        FOREIGN KEY(project_id,audit_id) REFERENCES intelligence_audits(project_id,id) ON DELETE CASCADE
    )""",
)


def history(db, pid):
    return [dict(row) for row in db.execute(
        "SELECT id,created_at,site_url FROM intelligence_audits WHERE project_id=? ORDER BY id DESC", (pid,)
    )]


def _save_opportunity(db, pid, audit_id, item):
    payload = {k: v for k, v in item.items() if k not in ("status", "id")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    return db.execute(
        """INSERT INTO intelligence_opportunities(project_id,audit_id,payload,fingerprint) VALUES(?,?,?,?)
           ON CONFLICT(project_id,audit_id,fingerprint) DO NOTHING""", (pid, audit_id, raw, digest)
    ).rowcount


def create(db, pid, own, rivals):
    ids = [own, *rivals]
    if len(ids) != len(set(ids)):
        raise ValueError("Каждый снимок можно выбрать один раз.")
    has_bridge = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_results'").fetchone() is not None
    with registry.atomic(db):
        inputs = {"profile": profiles.get_profile(db, pid), "organizations": registry.list_organizations(db, pid),
                  "sources": registry.list_sources(db, pid), "keywords": semantic.keywords(db, pid),
                  "clusters": semantic.clusters(db, pid), "sites": [],
                  "external_research": research.list_results(db, pid) if has_bridge else []}
        for scan_id in ids:
            scan = crawler.get_scan(db, pid, scan_id)
            if not scan or scan["status"] not in {"completed", "partial", "failed", "cancelled"} or (has_bridge and scan["excluded_from_analysis"]):
                raise ValueError("Выберите завершённый снимок текущего проекта.")
            inputs["sites"].append({"role": "own" if scan_id == own else "competitor", "scan": scan,
                                    "pages": crawler.list_pages(db, pid, scan_id)})
    comparison, findings, opportunities = engine.analyze(inputs)
    report = dict(schema_version="0.5", rules_version="0.5.0", inputs=inputs, comparison=comparison, findings=findings,
                  digital_profiles=research.compare_profiles(db, pid, [org["id"] for org in inputs["organizations"]]) if has_bridge else [])
    token = uuid4().hex
    with registry.atomic(db):
        audit_id = db.execute(
            "INSERT INTO intelligence_audits(project_id,site_url,token,report) VALUES(?,?,?,?)",
            (pid, comparison[0]["site_url"], token, json.dumps(report, ensure_ascii=False))
        ).lastrowid
        for item in opportunities:
            _save_opportunity(db, pid, audit_id, item)
    return audit_id


def load(db, pid, audit_id):
    row = db.execute("SELECT token,report,created_at FROM intelligence_audits WHERE project_id=? AND id=?",
                     (pid, audit_id)).fetchone()
    if row is None:
        raise ValueError("Аудит не найден в выбранном проекте.")
    report = json.loads(row["report"])
    report.update(audit_id=audit_id, audit_token=row["token"], created_at=row["created_at"])
    report["opportunities"] = [
        {**json.loads(item["payload"]), "id": item["id"], "status": item["status"]}
        for item in db.execute("SELECT id,status,payload FROM intelligence_opportunities WHERE project_id=? AND audit_id=? ORDER BY id",
                               (pid, audit_id))
    ]
    return report


def set_status(db, pid, audit_id, item_id, status):
    if status not in engine.STATUS:
        raise ValueError("Неизвестный статус.")
    with db:
        if not db.execute("UPDATE intelligence_opportunities SET status=? WHERE project_id=? AND audit_id=? AND id=?",
                          (status, pid, audit_id, item_id)).rowcount:
            raise ValueError("Возможность не найдена.")
