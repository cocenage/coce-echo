"""Project event timeline assembled from stored observations and user actions."""

from . import changes, storage


def events(db, pid, start=None, end=None):
    if start:
        storage._date(start, "start")
    if end:
        storage._date(end, "end")
    if start and end and start > end:
        raise ValueError("Начало периода позже окончания.")
    rows = []

    def add(day, kind, title, source, evidence, details=""):
        day = day[:10]
        if (not start or day >= start) and (not end or day <= end):
            rows.append({"date": day, "kind": kind, "title": title, "source": source,
                         "evidence": evidence, "details": details})

    for row in storage.manual_events(db, pid):
        add(row["occurred_on"], row["kind"], row["title"], "Ручная отметка", f"event:{row['id']}", row["details"])
    for row in db.execute("SELECT id,source_id,researched_at,information_source FROM research_results WHERE project_id=?", (pid,)):
        add(row["researched_at"], "research", "Исследован источник", row["information_source"], f"research:{row['id']}")
    for row in db.execute("SELECT id,site_url,created_at,status FROM crawl_scans WHERE project_id=?", (pid,)):
        add(row["created_at"], "scan", "Сканирование сайта", row["site_url"], f"scan:{row['id']}", row["status"])
    for row in db.execute("SELECT id,site_url,created_at FROM intelligence_audits WHERE project_id=?", (pid,)):
        add(row["created_at"], "audit", "Создан аудит", row["site_url"], f"audit:{row['id']}")
    for row in db.execute("""SELECT h.change_id,h.revision,h.status,h.created_at,p.id AS package_id,p.name
        FROM optimizer_history h JOIN optimizer_changes c ON c.id=h.change_id
        JOIN optimizer_packages p ON p.id=c.package_id WHERE p.project_id=?
        AND h.status IN ('approved','implemented','verified')""", (pid,)):
        title = {"approved": "Утверждена правка Optimizer", "implemented": "Отмечено фактическое внедрение",
                 "verified": "Проверено внедрение"}[row["status"]]
        add(row["created_at"], row["status"], title, row["name"],
            f"package:{row['package_id']}/change:{row['change_id']}/revision:{row['revision']}")
    for row in storage.metrics(db, pid):
        add(row["imported_at"], "metric", f"Добавлено наблюдение: {row['metric']}", row["platform"],
            f"metric:{row['id']}", f"Период {row['period_start']} — {row['period_end']}")
    for row in storage.positions(db, pid):
        add(row["imported_at"], "position", "Добавлено наблюдение позиции", row["platform"], f"position:{row['id']}")
    for row in changes.all_changes(db, pid):
        add(row["observed_on"], "competitor_change", f"Изменение: {row['field']}", row["source_url"], row["evidence"])
    from coce_echo.connect import service as connect

    connect_labels = {"implemented": "Внедрение через Connect", "pending": "Ожидает проверки Connect",
                      "verified": "Проверка Connect подтверждена", "mismatch": "Расхождение при проверке Connect",
                      "cancelled": "Операция Connect отменена", "recovery": "Требуется восстановление Connect"}
    for row in connect.events(db, pid):
        state = row["status"]
        if state in connect_labels:
            add(row["occurred_at"], "implemented" if state == "implemented" else f"connect_{state}",
                connect_labels[state], row["site"], f"connect:{row['operation_id']}/event:{row['id']}", row["detail"])
    return sorted(rows, key=lambda row: (row["date"], row["kind"], row["evidence"]), reverse=True)


def before_after_implementation(db, pid, implementation_date, platform, metric, unit, organization_id=None):
    """Find adjacent comparable observations around an implementation date; no attribution."""
    storage._date(implementation_date, "implementation_date")
    candidates = [row for row in storage.metrics(db, pid) if row["platform"] == platform
                  and row["metric"] == metric and row["unit"] == unit
                  and row["organization_id"] == organization_id]
    before = [row for row in candidates if row["period_end"] < implementation_date]
    after = [row for row in candidates if row["period_start"] >= implementation_date]
    pairs = [(left, right) for left in before for right in after
             if left["source"] == right["source"] and left["source_id"] == right["source_id"]
             if (storage._date(left["period_end"], "period_end") - storage._date(left["period_start"], "period_start")
                 == storage._date(right["period_end"], "period_end") - storage._date(right["period_start"], "period_start"))]
    if not pairs:
        raise ValueError("Нет сопоставимых периодов до и после отметки внедрения.")
    left, right = min(pairs, key=lambda pair: (implementation_date > pair[1]["period_start"],
                                              pair[1]["period_start"], pair[0]["period_end"]))
    return storage.compare_metrics(db, pid, platform, metric, unit, left["period_start"], left["period_end"],
                                   right["period_start"], right["period_end"], organization_id,
                                   left["source"], left["source_id"])
