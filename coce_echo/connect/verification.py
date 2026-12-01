"""Verify deployed values against fresh, successful Crawler observations."""

import json
from pathlib import Path
from threading import Thread

from coce_echo.crawler import storage as crawl
from coce_echo.crawler.worker import _supervise
from coce_echo.discovery.normalization import normalize_url
from coce_echo.discovery.registry import atomic
from coce_echo.optimizer.inputs import checked_text, json_text

from . import local, service


def _scannable(row):
    return row["platform"] == "website" and row["field"] in local.FIELDS


def _saved_checks(db, pid, oid):
    for event in service.events(db, pid, oid):
        if event["status"] in {"verified", "pending", "mismatch"} and event["detail"].startswith("["):
            checks = json.loads(event["detail"])
            if checks and all("status" in row for row in checks):
                return {row["id"]: row for row in checks}
    return {}


def _values(row, data):
    field, proposed = row["field"], row["proposed"]
    if field in {"h1", "h2", "h3"}:
        return (data.get("headings") or {}).get(field), [proposed]
    if field == "alt":
        matches = [image for image in data.get("images", [])
                   if normalize_url(image["url"]) == row["subject"]]
        return ({"alt": matches[0].get("alt")} if len(matches) == 1 else None), {"alt": proposed}
    if field == "schema":
        if any("json-ld" in note.lower() for note in data.get("warnings", [])):
            return None, local.json_ld(proposed)
        return (data.get("structured_data") or {}).get("json-ld"), local.json_ld(proposed)
    if field == "canonical":
        return data.get("canonical"), proposed
    return data.get(field), proposed


def start(db, pid, oid, logger):
    with atomic(db):
        service._lock(db)
        op = service.operation(db, pid, oid)
        if op["scan_floor"] is None or op["status"] not in {"implemented", "pending", "mismatch", "verified"}:
            raise ValueError("Сначала зафиксируйте внедрение.")
        targets = list(dict.fromkeys(row["target"] for row in op["payload"]["changes"] if _scannable(row)))
        if not targets:
            raise ValueError("Для этих полей доступна проверка по ручным доказательствам.")
        if any(scan["status"] in {"queued", "running"} for scan in crawl.list_scans(db, pid)):
            raise ValueError("Дождитесь завершения активного сканирования проекта.")
        service.mark(db, pid, oid, "pending", "Запрошен повторный Crawler.")
        # create_scan uses a connection context; keep the outer transaction intact.
        ids = [crawl.create_scan(db, pid, url, crawl.ScanSettings(max_pages=1, max_depth=0), commit=False)
               for url in targets]
    path = Path(db.execute("PRAGMA database_list").fetchone()["file"])

    def run():
        for ident in ids:
            _supervise(path, pid, ident, logger)

    Thread(target=run, daemon=True).start()
    return ids


def verify(db, pid, oid):
    with atomic(db):
        service._lock(db)
        op = service.operation(db, pid, oid)
        if op["scan_floor"] is None or op["status"] not in {"implemented", "pending", "verified", "mismatch"}:
            raise ValueError("Сначала зафиксируйте внедрение.")
        snapshots = {}
        for scan in crawl.list_scans(db, pid):
            if (scan["id"] <= op["scan_floor"] or scan["excluded_from_analysis"]
                    or scan["status"] not in {"completed", "partial", "failed"}):
                continue
            for page in crawl.list_pages(db, pid, scan["id"]):
                for url in {page["url"], page["final_url"]}:
                    snapshots.setdefault(normalize_url(url), (scan, page))
        saved = _saved_checks(db, pid, oid)
        checks = []
        for row in op["payload"]["changes"]:
            target = normalize_url(row["target"])
            if not _scannable(row):
                checks.append(saved.get(row["id"], {"id": row["id"], "status": "pending", "expected": row["proposed"]}))
                continue
            scan_page = snapshots.get(target)
            if scan_page is None:
                checks.append({"id": row["id"], "status": "pending", "expected": row["proposed"]})
                continue
            scan, page = scan_page
            evidence = f"scan:{scan['id']}/page:{page['id']}"
            if (not 200 <= (page["status_code"] or 0) < 300 or page["error"] or not page["data"]
                    or normalize_url(page["final_url"]) != target):
                checks.append({"id": row["id"], "status": "pending", "expected": row["proposed"],
                               "reason": page["error"] or "Целевой HTML недоступен.", "evidence": evidence})
                continue
            actual, expected = _values(row, page["data"])
            status = "pending" if actual is None else "verified" if actual == expected else "mismatch"
            check = {"id": row["id"], "status": status, "actual": actual, "expected": expected,
                     "evidence": evidence}
            if page["data"].get("seo_element_counts", {}).get(row["field"], 0) > 1:
                check.update(status="mismatch", reason="В HTML найдено несколько элементов этого поля.")
            checks.append(check)
        return _save(db, pid, oid, checks)


def verify_manual(db, pid, oid, checks):
    """Compare explicit observed values supplied by the operator for every revision."""
    with atomic(db):
        service._lock(db)
        op = service.operation(db, pid, oid)
        if op["scan_floor"] is None or op["status"] not in {"implemented", "pending", "verified", "mismatch"}:
            raise ValueError("Сначала зафиксируйте внедрение.")
        expected = {row["id"] for row in op["payload"]["changes"] if not _scannable(row)}
        if not expected or set(checks) != expected:
            raise ValueError("Укажите данные каждой правки, которую нужно проверить вручную.")
        saved = _saved_checks(db, pid, oid)
        results = []
        for row in op["payload"]["changes"]:
            if _scannable(row):
                results.append(saved.get(row["id"], {"id": row["id"], "status": "pending", "expected": row["proposed"]}))
                continue
            actual, evidence = checks[row["id"]]
            actual = checked_text(actual, 40000, True)
            evidence = checked_text(evidence, 4000, True)
            results.append({"id": row["id"], "status": "verified" if actual == row["proposed"] else "mismatch",
                            "actual": actual, "expected": row["proposed"], "evidence": evidence})
        return _save(db, pid, oid, results)


def _save(db, pid, oid, checks):
    states = {row["status"] for row in checks}
    status = "mismatch" if "mismatch" in states else "pending" if "pending" in states else "verified"
    detail = json_text(checks)
    last = service.events(db, pid, oid)[0]
    if (last["status"], last["detail"]) != (status, detail):
        service.mark(db, pid, oid, status, detail)
    return {"status": status, "checks": checks}
