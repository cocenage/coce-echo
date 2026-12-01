"""Validated, project-owned Watch observations and monitoring choices."""

import hashlib
import json
from datetime import date, datetime, timedelta, timezone

from coce_echo.discovery import registry

PLATFORMS = {"yandex_business", "yandex_webmaster", "2gis", "gsc", "google_business", "website", "other"}
METRICS = {"impressions", "views", "clicks", "search_queries", "calls", "routes", "actions", "rating", "reviews"}
POSITION_PLATFORMS = {"yandex", "google", "2gis", "other"}
RESULT_TYPES = {"organic", "maps", "ads"}
DEVICES = {"desktop", "mobile", "tablet", "all"}
METHODS = {"manual", "official_export", "external_report"}
EVENT_KINDS = {"campaign", "price_change", "publication", "listing_update", "seasonal_offer", "other"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _date(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field}: нужна дата YYYY-MM-DD.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{field}: нужна дата YYYY-MM-DD.") from error
    if parsed.isoformat() != value:
        raise ValueError(f"{field}: нужна дата YYYY-MM-DD.")
    return parsed


def _text(data, key, required=True, maximum=300):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ValueError(f"Поле {key} должно быть текстом до {maximum} символов.")
    return value.strip()


def _owned(db, pid, table, ident, label):
    if ident in (None, ""):
        return None
    if type(ident) is not int or ident < 1:
        raise ValueError(f"Некорректный {label}.")
    if db.execute(f"SELECT 1 FROM {table} WHERE project_id=? AND id=?", (pid, ident)).fetchone() is None:
        raise ValueError(f"{label} не найден в выбранном проекте.")
    return ident


def _fingerprint(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def prepare_metric(db, pid, data):
    if not isinstance(data, dict):
        raise ValueError("Наблюдение метрики должно быть объектом.")
    allowed = {"platform", "metric", "value", "unit", "period_start", "period_end", "source", "organization_id", "source_id"}
    if set(data) - allowed:
        raise ValueError(f"Неизвестное поле метрики: {sorted(set(data) - allowed)[0]}.")
    platform, metric = _text(data, "platform"), _text(data, "metric")
    if platform not in PLATFORMS or metric not in METRICS:
        raise ValueError("Неизвестная площадка или показатель.")
    start, end = _date(data.get("period_start"), "period_start"), _date(data.get("period_end"), "period_end")
    if start > end:
        raise ValueError("Начало периода позже окончания.")
    value = data.get("value")
    if value == "":
        value = None
    if value is not None:
        if isinstance(value, str):
            try:
                value = float(value.replace(",", "."))
            except ValueError as error:
                raise ValueError("Значение показателя должно быть числом или пустым.") from error
        if type(value) not in (int, float) or not 0 <= value < float("inf"):
            raise ValueError("Значение показателя должно быть неотрицательным конечным числом.")
        if metric == "rating" and value > 5:
            raise ValueError("Рейтинг должен быть от 0 до 5.")
        if metric != "rating" and not float(value).is_integer():
            raise ValueError("Для счётного показателя нужно целое число.")
    result = {"platform": platform, "metric": metric, "value": value, "unit": _text(data, "unit", maximum=40),
              "period_start": start.isoformat(), "period_end": end.isoformat(),
              "source": _text(data, "source", maximum=1000),
              "organization_id": _owned(db, pid, "discovery_organizations", data.get("organization_id"), "Организация"),
              "source_id": _owned(db, pid, "discovery_sources", data.get("source_id"), "Источник")}
    if result["organization_id"] is not None and result["source_id"] is not None:
        owner = db.execute("SELECT organization_id FROM discovery_sources WHERE project_id=? AND id=?",
                           (pid, result["source_id"])).fetchone()[0]
        if owner not in (None, result["organization_id"]):
            raise ValueError("Источник связан с другой организацией.")
    result["fingerprint"] = _fingerprint(result)
    return result


def prepare_position(db, pid, data):
    if not isinstance(data, dict):
        raise ValueError("Наблюдение позиции должно быть объектом.")
    allowed = {"keyword_id", "platform", "result_type", "region", "device", "observed_on",
               "position", "found_url", "organization_id", "method", "source"}
    if set(data) - allowed:
        raise ValueError(f"Неизвестное поле позиции: {sorted(set(data) - allowed)[0]}.")
    method = _text(data, "method")
    if method not in METHODS:
        raise ValueError("Нельзя считать обычный веб-поиск ChatGPT точной позицией; укажите ручную проверку или внешний отчёт.")
    source = _text(data, "source", maximum=1000)
    if any(name in source.casefold() for name in ("chatgpt", "чатгпт")):
        raise ValueError("ChatGPT не является источником точной поисковой позиции; укажите исходный отчёт площадки.")
    platform, kind, device = (_text(data, key) for key in ("platform", "result_type", "device"))
    if platform not in POSITION_PLATFORMS or kind not in RESULT_TYPES or device not in DEVICES:
        raise ValueError("Проверьте поисковую площадку, тип выдачи и устройство.")
    rank = data.get("position")
    if rank == "":
        rank = None
    if isinstance(rank, str):
        if not rank.isdecimal():
            raise ValueError("Позиция должна быть целым положительным числом или неизвестной.")
        rank = int(rank)
    if rank is not None and (type(rank) is not int or not 1 <= rank <= 2**63 - 1):
        raise ValueError("Позиция должна быть целым положительным числом или неизвестной.")
    url = _text(data, "found_url", required=False, maximum=2000)
    if url:
        registry.normalize_url(url)
    result = {"keyword_id": _owned(db, pid, "semantic_keywords", data.get("keyword_id"), "Запрос Semantic"),
              "platform": platform, "result_type": kind, "region": _text(data, "region", maximum=200),
              "device": device, "observed_on": _date(data.get("observed_on"), "observed_on").isoformat(),
              "position": rank, "found_url": url,
              "organization_id": _owned(db, pid, "discovery_organizations", data.get("organization_id"), "Организация"),
              "method": method, "source": source}
    if result["keyword_id"] is None:
        raise ValueError("Укажите запрос Semantic для наблюдения позиции.")
    result["fingerprint"] = _fingerprint(result)
    return result


def _insert(db, pid, table, prepared):
    keys = ["project_id", *prepared, "imported_at"]
    with registry.atomic(db):
        cursor = db.execute(f"INSERT INTO {table} ({','.join(keys)}) VALUES ({','.join('?' for _ in keys)}) "
                            "ON CONFLICT(project_id,fingerprint) DO NOTHING",
                            (pid, *prepared.values(), _now()))
        if cursor.rowcount:
            return cursor.lastrowid, True
        row = db.execute(f"SELECT id FROM {table} WHERE project_id=? AND fingerprint=?", (pid, prepared["fingerprint"])).fetchone()
        return row["id"], False


def add_metric(db, pid, data):
    return _insert(db, pid, "watch_metrics", prepare_metric(db, pid, data))


def add_position(db, pid, data):
    return _insert(db, pid, "watch_positions", prepare_position(db, pid, data))


def metrics(db, pid):
    return [dict(row) for row in db.execute("SELECT * FROM watch_metrics WHERE project_id=? ORDER BY period_end DESC,id DESC", (pid,))]


def positions(db, pid):
    return [dict(row) for row in db.execute("SELECT * FROM watch_positions WHERE project_id=? ORDER BY observed_on DESC,id DESC", (pid,))]


def compare_metrics(db, pid, platform, metric, unit, before_start, before_end, after_start, after_end,
                    organization_id=None, source=None, source_id=None):
    first = (_date(before_start, "before_start"), _date(before_end, "before_end"))
    second = (_date(after_start, "after_start"), _date(after_end, "after_end"))
    if (first[0] > first[1] or second[0] > second[1] or first[1] >= second[0]
            or first[1] - first[0] != second[1] - second[0]):
        raise ValueError("Периоды несопоставимы: нужны непересекающиеся интервалы одинаковой длины.")
    values = []
    for start, end in (first, second):
        rows = [r for r in metrics(db, pid) if r["platform"] == platform and r["metric"] == metric
                and r["unit"] == unit and r["period_start"] == start.isoformat()
                and r["period_end"] == end.isoformat() and r["organization_id"] == organization_id
                and r["source_id"] == source_id
                and (source is None or r["source"] == source)]
        if len(rows) != 1:
            raise ValueError("Периоды несопоставимы: для каждого нужен ровно один показатель с той же площадки и единицей.")
        values.append(rows[0])
    a, b = values
    if a["source"] != b["source"]:
        raise ValueError("Периоды несопоставимы: источники данных различаются.")
    return {"before": a, "after": b,
            "delta": None if a["value"] is None or b["value"] is None else b["value"] - a["value"],
            "causal_claim": False}


def add_event(db, pid, data):
    if not isinstance(data, dict) or set(data) - {"kind", "occurred_on", "title", "details"}:
        raise ValueError("Некорректная запись события.")
    kind = _text(data, "kind")
    if kind not in EVENT_KINDS:
        raise ValueError("Неизвестный вид события.")
    values = (pid, kind, _date(data.get("occurred_on"), "occurred_on").isoformat(),
              _text(data, "title"), _text(data, "details", required=False, maximum=4000), _now())
    with registry.atomic(db):
        return db.execute("INSERT INTO watch_events(project_id,kind,occurred_on,title,details,created_at) VALUES(?,?,?,?,?,?)", values).lastrowid


def manual_events(db, pid):
    return [dict(row) for row in db.execute("SELECT * FROM watch_events WHERE project_id=? ORDER BY occurred_on DESC,id DESC", (pid,))]


def add_monitor(db, pid, sid, kind, every_days):
    source = db.execute(
        "SELECT source_type FROM discovery_sources WHERE project_id=? AND id=?", (pid, sid)).fetchone()
    if source is None:
        raise ValueError("Источник не найден в выбранном проекте.")
    if kind not in {"crawl", "research"} or (kind == "crawl" and source["source_type"] != "website"):
        raise ValueError("HTTP-проверка доступна только для сайтов; выберите внешнее исследование.")
    if type(every_days) is not int or not 1 <= every_days <= 365:
        raise ValueError("Периодичность должна быть от 1 до 365 дней.")
    with registry.atomic(db):
        db.execute("""INSERT INTO watch_monitors(project_id,source_id,kind,every_days,created_at)
                      VALUES(?,?,?,?,?) ON CONFLICT(project_id,source_id,kind)
                      DO UPDATE SET every_days=excluded.every_days""", (pid, sid, kind, every_days, _now()))
        return db.execute("SELECT id FROM watch_monitors WHERE project_id=? AND source_id=? AND kind=?",
                          (pid, sid, kind)).fetchone()["id"]


def monitors(db, pid):
    return [dict(row) for row in db.execute("""SELECT m.*,s.original_url,s.source_type,s.organization_id
        FROM watch_monitors m JOIN discovery_sources s ON s.project_id=m.project_id AND s.id=m.source_id
        WHERE m.project_id=? ORDER BY m.id""", (pid,))]


def monitor_status(db, pid, monitor_id, today=None):
    from coce_echo.crawler import storage as crawler
    monitor = next((row for row in monitors(db, pid) if row["id"] == monitor_id), None)
    if monitor is None:
        raise ValueError("Объект мониторинга не найден.")
    today = today or date.today()
    last_observed, last_error, changes_count = None, "", 0
    if monitor["kind"] == "research":
        row = db.execute("""SELECT researched_at,limitations FROM research_results WHERE project_id=? AND source_id=?
            ORDER BY researched_at DESC,id DESC LIMIT 1""", (pid, monitor["source_id"])).fetchone()
        if row:
            last_observed = row["researched_at"][:10]
            last_error = row["limitations"]
    else:
        rows = [scan for scan in crawler.list_scans(db, pid)
                if registry.normalize_url(scan["site_url"]) == registry.normalize_url(monitor["original_url"])]
        for scan in rows:
            if not last_observed and scan["status"] in {"completed", "partial"} and crawler.list_pages(db, pid, scan["id"]):
                last_observed = (scan["finished_at"] or scan["created_at"])[:10]
            if not last_error and scan["status"] in {"failed", "partial"}:
                last_error = "; ".join(scan["notes"])[-1000:]
    if monitor["organization_id"]:
        from . import changes
        changes_count = len([row for row in changes.all_changes(db, pid, monitor["organization_id"])
                             if row.get("source_id") == monitor["source_id"]])
    next_check = date.fromisoformat(last_observed) + timedelta(days=monitor["every_days"]) if last_observed else today
    return {**monitor, "last_observed": last_observed, "next_check": next_check.isoformat(),
            "overdue": last_observed is None or next_check < today,
            "changes": changes_count, "last_error": last_error}


def trigger_monitor(db, pid, monitor_id):
    from coce_echo import research
    monitor = next((row for row in monitors(db, pid) if row["id"] == monitor_id), None)
    if monitor is None:
        raise ValueError("Объект мониторинга не найден.")
    if monitor["kind"] == "crawl":
        return {"batch_id": research.create_batch(db, pid, [monitor["source_id"]])}
    return {"job": research.create_job(db, pid, monitor["source_id"])}
