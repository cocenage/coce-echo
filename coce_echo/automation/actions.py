"""Derive project tasks from module records and retain operator decisions."""

import json
from datetime import date, timedelta

from coce_echo import research
from coce_echo.connect import service as connect
from coce_echo.crawler import storage as crawler
from coce_echo.discovery import registry
from coce_echo.intelligence import store as intelligence
from coce_echo.media import library as media
from coce_echo.optimizer import store as optimizer
from coce_echo.semantic import storage as semantic
from coce_echo.watch import storage as watch

from . import brand, common, reviews

FRESH_DAYS = 30


def collect(db, pid, today=None):
    today = today or date.today()
    cutoff = (today - timedelta(days=FRESH_DAYS)).isoformat()
    tasks = []

    def add(identity, module, target, reason, priority=2, due=None):
        tasks.append((identity, module, str(target), reason, priority, due or today.isoformat()))

    orgs = registry.list_organizations(db, pid)
    sources = registry.list_sources(db, pid)
    observed = {}
    for row in research.list_results(db, pid):
        if row["facts"]:
            observed[row["source_id"]] = max(observed.get(row["source_id"], ""), row["researched_at"][:10])
    scans = [row for row in crawler.list_scans(db, pid) if not row["excluded_from_analysis"]]
    latest = {}
    for scan in scans:
        if scan["status"] in {"completed", "partial"} and db.execute("""SELECT 1 FROM crawl_pages WHERE project_id=? AND scan_id=?
                AND status_code BETWEEN 200 AND 299 AND error='' LIMIT 1""", (pid, scan["id"])).fetchone():
            latest.setdefault(registry.normalize_url(scan["site_url"]), scan)
    latest_jobs = {}
    for row in research.list_jobs(db, pid):
        latest_jobs.setdefault(row["source_id"], row)
    pending_jobs = {sid: row for sid, row in latest_jobs.items() if row["result_id"] is None}
    fresh_sources, researched = 0, set()
    for row in sources:
        scan = latest.get(row["normalized_url"])
        day = max(observed.get(row["id"], ""), scan["created_at"][:10] if scan else "")
        if day and row["organization_id"] is not None:
            researched.add(row["organization_id"])
        fresh_sources += day >= cutoff
        if day < cutoff and (row["source_type"] == "website" or row["id"] not in pending_jobs):
            module = "Crawler" if row["source_type"] == "website" else "Research Bridge"
            add(f"source:{row['id']}:{day}", module, row["original_url"],
                "Наблюдение старше 30 дней" if day else "Пока нет наблюдений по источнику", 2)
    for row in pending_jobs.values():
        add(f"research:{row['source_id']}", "Research Bridge", row["original_url"],
            f"Задание №{row['id']} ждёт результата.", 2)
    if not sources:
        add("discovery:no-source", "Discovery", "Реестр источников", "Добавьте источник для исследования.")

    keys = semantic.keywords(db, pid)
    if not keys:
        add("semantic:empty", "Semantic", "Семантическое ядро", "Добавьте запросы или кандидатов.")
    reports = intelligence.history(db, pid)
    findings = 0
    for audit in reports[:1]:
        for row in db.execute("""SELECT id,payload FROM intelligence_opportunities WHERE project_id=?
              AND audit_id=? AND status='open'""", (pid, audit["id"])):
            payload = json.loads(row["payload"])
            findings += 1
            add(f"audit:{audit['id']}:{row['id']}", "Intelligence", f"Аудит №{audit['id']}, находка №{row['id']}",
                payload["description"], 1 if payload.get("priority") == "high" else 2)
    assets = media.assets(db, pid)
    prepared = {row["asset_id"] for row in media.history(db, pid)}
    for item in assets:
        if item["id"] not in prepared:
            add(f"media:{item['id']}", "Media", item["original_name"], "Подготовьте фотографию для площадки.", 3)

    pending, packages = 0, optimizer.packages(db, pid)
    deployed = set()
    for operation in connect.operations(db, pid):
        oid = operation["id"]
        record = connect.operation(db, pid, oid)
        if record["scan_floor"] is not None and record["status"] != "cancelled":
            deployed.update((row["id"], row["revision"]) for row in record["payload"]["changes"])
        if operation["status"] in {"approved", "applying", "recovery", "rolling_back", "implemented", "pending", "mismatch"}:
            add(f"connect:{oid}:{operation['status']}", "Connect", f"Операция №{oid}",
                connect.STATUSES[operation["status"]], 1)
    for pkg in packages:
        report = optimizer.audit(db, pid, pkg["id"])
        for row in optimizer.changes(db, pid, pkg["id"]):
            target = f"Пакет №{pkg['id']}, правка №{row['id']}"
            if row["status"] in {"draft", "review"}:
                add(f"optimizer:{row['id']}:{row['revision']}", "Optimizer", target, "Проверьте проект правки.", 2)
            elif row["status"] == "approved" and (row["id"], row["revision"]) not in deployed:
                stale = optimizer.stale(db, pid, report, row)
                pending += not stale
                add(f"approved:{row['id']}:{row['revision']}:{stale}", "Optimizer" if stale else "Connect",
                    target, "Исходное наблюдение устарело." if stale else "Актуальная правка ожидает внедрения.", 1)
    overdue = []
    for monitor in watch.monitors(db, pid):
        item = watch.monitor_status(db, pid, monitor["id"], today=today)
        if item["overdue"]:
            overdue.append(item)
            add(f"watch:{item['id']}:{item['last_observed']}", "Watch", item["original_url"],
                "Наступил срок повторной проверки.", 1, item["next_check"] if item["last_observed"] else None)
    for row in reviews.queue(db, pid):
        revision = row["revision"]
        if not revision or revision["state"] in {"draft", "approved"}:
            add(f"review:{row['id']}:{revision['id'] if revision else 0}", "Отзывы", f"Отзыв №{row['id']}",
                "Подготовьте или проверьте ответ на отзыв.", 2)
    facts = brand.get(db, pid)
    summary = {"Поля профиля бренда": sum(bool(value) for value in facts.values()),
               "Организаций исследовано": len(researched), "Организаций в реестре": len(orgs),
               "Источников с наблюдением за 30 дней": fresh_sources, "Источников в реестре": len(sources),
               "Снимков с данными за 30 дней": sum(row["created_at"][:10] >= cutoff for row in latest.values()),
               "Ключей в ядре": sum(row["status"] != "excluded" for row in keys),
               "Подтверждённых ключей": sum(row["status"] == "confirmed" for row in keys),
               "Открытых находок последнего аудита": findings,
               "Пакетов Optimizer": len(packages), "Правок ожидают внедрения": pending,
               "Просроченных проверок": len(overdue)}
    return summary, tasks, overdue


def sync(db, pid, today=None):
    day = (today or date.today()).isoformat()
    with registry.atomic(db):
        common.lock(db)
        _, candidates, _ = collect(db, pid, today)
        db.execute("UPDATE automation_actions SET active=0 WHERE project_id=? AND active=1", (pid,))
        db.executemany("""INSERT INTO automation_actions(project_id,identity,module,target,reason,priority,due,status)
            VALUES(?,?,?,?,?,?,?,'open') ON CONFLICT(project_id,identity)
            DO UPDATE SET active=1,reason=excluded.reason,priority=excluded.priority,target=excluded.target""",
                       [(pid, *item) for item in candidates])
        db.execute("""UPDATE automation_actions SET status='open',deferred_until=NULL
            WHERE project_id=? AND status='deferred' AND deferred_until<=?""", (pid, day))
    return [dict(row) for row in db.execute("""SELECT * FROM automation_actions WHERE project_id=?
        ORDER BY active DESC,priority,due,id""", (pid,))]


def decide(db, pid, ident, status, reason, until=None):
    from coce_echo.optimizer.inputs import checked_text

    reason = checked_text(reason, 1000, True)
    if status not in {"done", "dismissed", "deferred"}:
        raise ValueError("Выберите решение по задаче.")
    if status == "deferred" and (not until or date.fromisoformat(until) <= date.today()):
        raise ValueError("Укажите будущую дату.")
    with registry.atomic(db):
        common.lock(db)
        if not db.execute("""UPDATE automation_actions SET status=?,decision=?,deferred_until=?
                WHERE project_id=? AND id=? AND active=1 AND status IN ('open','deferred')""",
                          (status, reason, until if status == "deferred" else None, pid, ident)).rowcount:
            raise ValueError("Задача уже закрыта или недоступна.")
        common.event(db, pid, "action", ident, status, {"reason": reason, "until": until})
