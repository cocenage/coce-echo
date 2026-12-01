"""Connection registry, approved previews and recoverable local operations."""

import difflib
import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from coce_echo.crawler.transport import checked_url
from coce_echo.discovery.normalization import normalize_url
from coce_echo.discovery.registry import atomic
from coce_echo.intelligence.engine import evidence_index
from coce_echo.optimizer import inputs, store
from coce_echo.semantic.storage import keywords

from . import local

ADAPTERS = {
    "manual": ("Ручное внедрение", "Чек-лист, тексты и фото"),
    "html": ("Локальный HTML", "HTML, резервная копия и откат"),
    "codex": ("Задание для Codex", "Техническое задание и импорт отчёта"),
    "json": ("Универсальный JSON", "Версионированный пакет и импорт отчёта"),
}
STATUSES = {
    "prepared": "Подготовлено", "approved": "Утверждено", "applying": "Запись начата",
    "implemented": "Внедрено", "pending": "Ожидает проверки", "verified": "Подтверждено",
    "mismatch": "Обнаружено расхождение", "cancelled": "Отменено",
    "recovery": "Требуется восстановление", "rolling_back": "Откат начат",
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _lock(db):
    # Acquire the SQLite write lock before reading preconditions or touching files.
    db.execute("UPDATE connect_operations SET status=status WHERE 0")


def _connection(db, pid, cid):
    row = db.execute("SELECT * FROM connect_connections WHERE project_id=? AND id=?", (pid, cid)).fetchone()
    if not row:
        raise ValueError("Подключение не найдено в проекте.")
    return dict(row)


def connections(db, pid):
    return [dict(row) for row in db.execute("SELECT * FROM connect_connections WHERE project_id=? ORDER BY id", (pid,))]


def add_connection(db, pid, name, kind, site, root=""):
    name = inputs.checked_text(name, 250, True)
    if kind not in ADAPTERS:
        raise ValueError("Выберите адаптер Connect.")
    site = checked_url(inputs.checked_text(site, 4000, True))
    if kind == "html":
        root = str(local.root_path(inputs.checked_text(root, 4000, True)))
    elif root:
        raise ValueError("Локальная папка доступна только адаптеру HTML.")
    with atomic(db):
        return db.execute("INSERT INTO connect_connections(project_id,name,kind,site,root) VALUES(?,?,?,?,?)",
                          (pid, name, kind, site, root)).lastrowid


def check_connection(db, pid, cid):
    connection = _connection(db, pid, cid)
    try:
        checked_url(connection["site"])
        if connection["kind"] == "html":
            local.root_path(connection["root"])
        status, detail = "ready", "Локальная конфигурация проверена."
    except (ValueError, OSError) as error:
        status, detail = "unavailable", str(error)
    with atomic(db):
        db.execute("UPDATE connect_connections SET status=?,checked_at=?,check_detail=? WHERE project_id=? AND id=?",
                   (status, now(), detail, pid, cid))
    return status, detail


def _origin(url):
    parsed = urlsplit(normalize_url(checked_url(url)))
    return parsed.scheme, parsed.netloc


def _eligible(db, pid, package_id, connection):
    audit = store.audit(db, pid, package_id)
    context = evidence_index(audit["inputs"])
    keys = {row["id"]: row["phrase"] for row in keywords(db, pid)}
    included, omitted = [], []
    for row in store.changes(db, pid, package_id):
        page = row["basis"]["context"].get("profile_url") if row["field"] == "review_response" else row["target"]
        if row["field"] == "review_response":
            page = inputs.settings(db, pid, row["platform"]).get("url")
        if not page or _origin(page) != _origin(connection["site"]):
            continue
        if row["platform"] != "website" and normalize_url(page) != normalize_url(connection["site"]):
            continue
        if row["platform"] == "website":
            target, site = urlsplit(page), urlsplit(connection["site"])
            page = urlunsplit((site.scheme, site.netloc, target.path, target.query, ""))
        if row["status"] != "approved" or store.stale(db, pid, audit, row):
            omitted.append(f"№{row['id']}: нужно актуальное утверждение Optimizer.")
            continue
        included.append({
            "id": row["id"], "revision": row["revision"], "platform": row["platform"], "target": page,
            "field": row["field"], "subject": row["subject"], "original": row["basis"]["original"],
            "proposed": row["proposed"], "reason": row["reason"], "basis": row["basis"],
            "keywords": [keys[ident] for ident in row["keyword_ids"] if ident in keys],
            "evidence": {ref: context[ref] for ref in row["evidence"]},
        })
    return included, omitted


def preview(db, pid, cid, package_id, mapping=None):
    conn = _connection(db, pid, cid)
    pkg = store.package(db, pid, package_id)
    rows, omitted = _eligible(db, pid, package_id, conn)
    conflicts = [] if rows else ["Нет актуальных утверждённых правок для этого подключения."]
    files = []
    if conn["kind"] == "html":
        groups = defaultdict(list)
        used = {}
        for row in rows:
            relative = (mapping or {}).get(row["target"], "").strip().replace("\\", "/")
            canonical = os.path.normcase(relative)
            if not relative:
                conflicts.append(f"Выберите HTML-файл для {row['target']}.")
            elif canonical in used and used[canonical] != (relative, row["target"]):
                conflicts.append(f"Один файл указан для нескольких страниц или под разными именами: {relative}.")
            else:
                used[canonical] = relative, row["target"]
                groups[relative].append(row)
        if len(groups) > 30:
            conflicts.append("В одной локальной операции допускается до 30 файлов.")
        else:
            identities = set()
            for path, group in groups.items():
                try:
                    _, info = local.target(conn["root"], path)
                    identity = (info.st_dev, info.st_ino)
                    if identity in identities:
                        raise ValueError("Файл уже выбран по другому пути.")
                    identities.add(identity)
                    original = local.read(conn["root"], path)
                    updated = local.edit(original, group)
                except (OSError, ValueError, RecursionError) as error:
                    conflicts.append(f"{path}: {error}")
                    continue
                diff = "".join(difflib.unified_diff(
                    original.decode("utf-8-sig").splitlines(keepends=True),
                    updated.decode("utf-8-sig").splitlines(keepends=True), "до/" + path, "после/" + path))
                files.append(dict(path=path, original=original, updated=updated, before_hash=local.digest(original),
                                  after_hash=local.digest(updated), diff=diff))
    signatures = [[row["path"], row["before_hash"], row["after_hash"]] for row in files]
    return dict(connection=conn, package=pkg, changes=rows, conflicts=conflicts, omitted=omitted, files=files,
                token=local.digest(inputs.json_text([pid, cid, package_id, rows, signatures]).encode()))


def operations(db, pid):
    return [dict(row) for row in db.execute("""SELECT o.id,o.status,o.created_at,c.name,p.name AS package_name
        FROM connect_operations o JOIN connect_connections c ON c.id=o.connection_id
        JOIN optimizer_packages p ON p.id=o.package_id WHERE o.project_id=? ORDER BY o.id DESC""", (pid,))]


def operation(db, pid, oid):
    row = db.execute("SELECT * FROM connect_operations WHERE project_id=? AND id=?", (pid, oid)).fetchone()
    if not row:
        raise ValueError("Операция не найдена в проекте.")
    return {**row, "payload": json.loads(row["payload"])}


def events(db, pid, oid=None):
    return [dict(row) for row in db.execute("""SELECT e.*,c.site FROM connect_events e
        JOIN connect_operations o ON o.project_id=e.project_id AND o.id=e.operation_id
        JOIN connect_connections c ON c.project_id=o.project_id AND c.id=o.connection_id
        WHERE e.project_id=? AND (? IS NULL OR e.operation_id=?) ORDER BY e.id DESC""", (pid, oid, oid))]


def mark(db, pid, oid, status, detail="", floor=False):
    db.execute("""UPDATE connect_operations SET status=?,scan_floor=CASE WHEN ? THEN
        (SELECT coalesce(max(id),0) FROM crawl_scans WHERE project_id=?) ELSE scan_floor END
        WHERE project_id=? AND id=?""", (status, floor, pid, pid, oid))
    db.execute("INSERT INTO connect_events(project_id,operation_id,status,occurred_at,detail) VALUES(?,?,?,?,?)",
               (pid, oid, status, now(), detail))


def _new_operation(db, plan, status):
    conn, pkg = plan["connection"], plan["package"]
    pid = conn["project_id"]
    if conn["kind"] == "html" and db.execute("""SELECT 1 FROM connect_operations
            WHERE status IN ('approved','applying','rolling_back','recovery') LIMIT 1""").fetchone():
        raise ValueError("Завершите или восстановите предыдущую локальную операцию.")
    revisions = {(row["id"], row["revision"]) for row in plan["changes"]}
    for saved in db.execute("""SELECT payload FROM connect_operations WHERE project_id=? AND connection_id=?
            AND package_id=? AND status!='cancelled'""", (pid, conn["id"], pkg["id"])):
        if revisions & {(row["id"], row["revision"]) for row in json.loads(saved["payload"])["changes"]}:
            raise ValueError("Для этих ревизий уже есть операция на выбранном подключении.")
    targets = {(row["platform"], normalize_url(row["target"])) for row in plan["changes"]}
    photos = [row for row in store.photos(db, pid, pkg["id"]) if (row["platform"], normalize_url(row["target"])) in targets]
    payload = {"changes": plan["changes"], "photos": photos, "site": conn["site"], "kind": conn["kind"]}
    oid = db.execute("""INSERT INTO connect_operations(project_id,connection_id,package_id,status,token,payload,created_at)
        VALUES(?,?,?,?,?,?,?)""", (pid, conn["id"], pkg["id"], status, uuid4().hex, inputs.json_text(payload), now())).lastrowid
    mark(db, pid, oid, status)
    return oid


def prepare(db, pid, cid, package_id, token):
    with atomic(db):
        _lock(db)
        plan = preview(db, pid, cid, package_id)
        _check_plan(plan, token)
        if plan["connection"]["kind"] == "html":
            raise ValueError("Для HTML нужно выбрать файлы и подтвердить запись.")
        return _new_operation(db, plan, "prepared")


def _check_plan(plan, token):
    if plan["token"] != token or plan["conflicts"]:
        raise ValueError("Предпросмотр устарел или содержит конфликт. Проверьте исходные данные заново.")


def backups(db, pid, oid):
    operation(db, pid, oid)
    return [dict(row) for row in db.execute("""SELECT * FROM connect_backups WHERE project_id=? AND operation_id=?
        ORDER BY path""", (pid, oid))]


def apply_local(db, pid, cid, package_id, mapping, token):
    with atomic(db):
        _lock(db)
        plan = preview(db, pid, cid, package_id, mapping)
        _check_plan(plan, token)
        conn = plan["connection"]
        if conn["kind"] != "html":
            raise ValueError("Запись файлов доступна только адаптеру HTML.")
        oid = _new_operation(db, plan, "approved")
        db.executemany("INSERT INTO connect_backups VALUES(?,?,?,?,?,?)",
                       [(pid, oid, row["path"], row["original"], row["before_hash"], row["after_hash"])
                        for row in plan["files"]])
        mark(db, pid, oid, "applying")
    # The backup and approved journal entry are durable before the first write.
    failure = None
    with atomic(db):
        _lock(db)
        if operation(db, pid, oid)["status"] != "applying":
            raise ValueError("Операция уже была отменена.")
        written = []
        try:
            fresh = preview(db, pid, cid, package_id, mapping)
            _check_plan(fresh, token)
            for row in plan["files"]:
                local.replace(conn["root"], row["path"], row["before_hash"], row["updated"])
                written.append(row)
        except (OSError, ValueError) as error:
            errors = _restore(conn["root"], written)
            failure = f"Операция №{oid}: {error}"
            mark(db, pid, oid, "recovery" if errors else "cancelled", "\n".join([failure, *errors]))
        else:
            mark(db, pid, oid, "implemented", "Локальные файлы записаны.", floor=True)
    if failure:
        raise ValueError(failure)
    return oid


def _restore(root, rows):
    errors = []
    for row in reversed(rows):
        try:
            local.replace(root, row["path"], row["after_hash"], row["original"])
        except (OSError, ValueError) as error:
            errors.append(f"{row['path']}: {error}")
    return errors


def _rollback_rows(db, pid, oid, root):
    pending = []
    for row in backups(db, pid, oid):
        actual = local.digest(local.read(root, row["path"]))
        if local.digest(row["original"]) != row["before_hash"]:
            raise ValueError(f"Контрольная сумма резервной копии не совпала: {row['path']}.")
        if actual == row["before_hash"]:
            continue
        if actual != row["after_hash"]:
            raise ValueError(f"Файл изменён после Connect: {row['path']}. Откат остановлен.")
        pending.append(row)
    return pending


def rollback(db, pid, oid, confirmed):
    if confirmed is not True:
        raise ValueError("Подтвердите восстановление файлов из резервной копии.")
    with atomic(db):
        _lock(db)
        op = operation(db, pid, oid)
        conn = _connection(db, pid, op["connection_id"])
        if conn["kind"] != "html" or op["status"] == "cancelled":
            raise ValueError("Для этой операции восстановление недоступно.")
        _rollback_rows(db, pid, oid, conn["root"])
        mark(db, pid, oid, "rolling_back")
    with atomic(db):
        _lock(db)
        if operation(db, pid, oid)["status"] != "rolling_back":
            raise ValueError("Состояние операции изменилось.")
        try:
            pending = _rollback_rows(db, pid, oid, conn["root"])
            errors = _restore(conn["root"], pending)
        except (ValueError, OSError) as error:
            errors = [str(error)]
        mark(db, pid, oid, "recovery" if errors else "cancelled",
             "\n".join(errors) if errors else "Исходные файлы восстановлены.")
    if errors:
        raise ValueError("Откат остановлен. Причины сохранены в истории операции.")
