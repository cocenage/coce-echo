"""Persisted sequences. Each local effect and its checkpoint share one transaction."""

import json

from coce_echo import research
from coce_echo.connect import service as connect
from coce_echo.crawler import storage as crawler
from coce_echo.discovery import profiles, queries, registry
from coce_echo.intelligence import store as intelligence
from coce_echo.media import library as media
from coce_echo.optimizer import store as optimizer
from coce_echo.optimizer.inputs import json_text
from coce_echo.semantic import storage as semantic

from . import actions, batch, common, reviews

WORKFLOWS = {
    "initial": ("Первичное исследование бизнеса", ("queries", "sources", "research", "observations", "semantic")),
    "competitors": ("Исследование конкурентов", ("sources", "research", "observations")),
    "audit": ("Повторный SEO-аудит", ("scans", "audit")),
    "local": ("Локальная SEO-оптимизация", ("audit_ref", "package", "connect")),
    "photos": ("Подготовка фотографий", ("asset", "media")),
    "reviews": ("Работа с отзывами", ("reviews", "review_task", "review_complete")),
    "monitor": ("Периодический мониторинг", ("due", "monitoring")),
}
LABELS = {
    "queries": ("Сформировать поисковые запросы", "Discovery"),
    "sources": ("Выбрать источники из реестра", "Discovery"),
    "research": ("Создать пакетное задание", "Пакетное исследование"),
    "observations": ("Сверить импортированные наблюдения", "Пакетное исследование"),
    "semantic": ("Добавить запросы и кандидатов", "Semantic"),
    "scans": ("Выбрать сохранённые снимки", "Crawler"),
    "audit": ("Создать новый аудит", "Intelligence"),
    "audit_ref": ("Выбрать аудит", "Intelligence"),
    "package": ("Создать пакет для утверждения", "Optimizer"),
    "connect": ("Проверить операцию внедрения", "Connect"),
    "asset": ("Выбрать фото и пресет", "Media"),
    "media": ("Обработать фото", "Media"),
    "reviews": ("Выбрать отзывы", "Отзывы"),
    "review_task": ("Создать задание по отзывам", "Отзывы"),
    "review_complete": ("Проверить ручные решения по ответам", "Отзывы"),
    "due": ("Собрать список просроченных проверок", "Watch"),
    "monitoring": ("Сверить новые наблюдения Watch", "Watch"),
}


def list_runs(db, pid):
    return [dict(row) for row in db.execute("SELECT * FROM automation_runs WHERE project_id=? ORDER BY id DESC", (pid,))]


def get(db, pid, ident):
    row = db.execute("SELECT * FROM automation_runs WHERE project_id=? AND id=?", (pid, ident)).fetchone()
    if not row:
        raise ValueError("Сценарий не найден в проекте.")
    steps = [{**step, "result": json.loads(step["result"]) if step["result"] else None,
              "dependencies": json.loads(step["dependencies"])} for step in db.execute(
        "SELECT * FROM automation_steps WHERE project_id=? AND run_id=? ORDER BY position", (pid, ident))]
    return {**row, "steps": steps}


def create(db, pid, kind):
    if kind not in WORKFLOWS:
        raise ValueError("Выберите сценарий.")
    with registry.atomic(db):
        ident = db.execute("INSERT INTO automation_runs(project_id,kind,state,created_at) VALUES(?,?,'open',?)",
                           (pid, kind, common.now())).lastrowid
        previous = []
        for index, name in enumerate(WORKFLOWS[kind][1]):
            db.execute("INSERT INTO automation_steps VALUES(?,?,?,?,?,?,NULL,NULL)",
                       (pid, ident, name, index, json_text(previous), "waiting"))
            previous = [name]
        common.event(db, pid, "run", ident, "created", {"kind": kind})
    return ident


def _state(db, pid, ident, expected, target):
    with registry.atomic(db):
        common.lock(db)
        if not db.execute("UPDATE automation_runs SET state=? WHERE project_id=? AND id=? AND state=?",
                          (target, pid, ident, expected)).rowcount:
            raise ValueError("Переход недоступен для этого сценария.")
        common.event(db, pid, "run", ident, target)


def cancel(db, pid, ident):
    _state(db, pid, ident, "open", "cancelled")


def resume(db, pid, ident):
    _state(db, pid, ident, "cancelled", "open")


def _selection(params, key, available):
    selected = params.get(key)
    if (not isinstance(selected, list) or not selected or len(selected) > 50
            or any(type(value) is not int or value not in available for value in selected)
            or len(selected) != len(set(selected))):
        raise ValueError("Выберите от 1 до 50 разных объектов текущего проекта.")
    return selected


def _run_step(db, pid, name, params, previous):
    if name == "queries":
        rows = queries.save_queries(db, pid, queries.generate_queries(profiles.get_profile(db, pid)))
        return {"query_ids": [row["id"] for row in rows if row["enabled"]]}
    if name == "sources":
        return {"source_ids": _selection(params, "source_ids", {row["id"] for row in registry.list_sources(db, pid)})}
    if name == "research":
        return {"batch_id": batch.create(db, pid, previous["sources"]["source_ids"])["id"]}
    if name == "observations":
        task = batch.get(db, pid, previous["research"]["batch_id"])
        jobs = {row["id"]: row["result_id"] for row in research.list_jobs(db, pid)}
        ids = [jobs[row["job_id"]] for row in task["items"]]
        if not all(ids):
            raise ValueError("Импортируйте результат для каждого задания из этого пакета.")
        return {"result_ids": ids}
    if name == "semantic":
        rows = [{"phrase": row["text"], "source_ref": str(row["id"])} for row in queries.list_queries(db, pid)
                if row["enabled"] and row["id"] in previous["queries"]["query_ids"]]
        imported = semantic.add_keywords(db, pid, rows, "discovery")
        allowed = {f"research:{rid}" for rid in previous["observations"]["result_ids"]}
        candidates = [row for row in research.semantic_rows(db, pid) if row["source_ref"].split(" · ")[0] in allowed
                      and len(row["phrase"]) <= 1000 and semantic.lemmas(row["phrase"])]
        return {"new_keywords": imported + semantic.add_keywords(db, pid, candidates, "external_research")}
    if name == "scans":
        allowed = {row["id"] for row in crawler.list_scans(db, pid)
                   if row["status"] in {"completed", "partial"} and not row["excluded_from_analysis"]}
        own = params.get("own")
        rivals = params.get("rivals", [])
        if type(own) is not int or own not in allowed:
            raise ValueError("Выберите снимок собственного сайта.")
        if rivals:
            _selection(params, "rivals", allowed - {own})
        return {"own": own, "rivals": rivals}
    if name == "audit":
        data = previous["scans"]
        return {"audit_id": intelligence.create(db, pid, data["own"], data["rivals"])}
    if name == "audit_ref":
        ident = _selection({"id": [params.get("audit_id")]}, "id", {row["id"] for row in intelligence.history(db, pid)})[0]
        return {"audit_id": ident}
    if name == "package":
        return {"package_id": optimizer.create(db, pid, previous["audit_ref"]["audit_id"], params.get("name", ""))}
    if name == "connect":
        op = connect.operation(db, pid, params.get("operation_id"))
        if (op["package_id"] != previous["package"]["package_id"] or op["scan_floor"] is None
                or op["status"] not in {"implemented", "pending", "verified", "mismatch"}):
            raise ValueError("Выберите уже внедрённую операцию созданного пакета в Connect.")
        return {"operation_id": op["id"], "status": op["status"]}
    if name == "asset":
        ident, preset = params.get("asset_id"), params.get("preset")
        media.asset(db, pid, ident)
        if preset not in media.profiles(db, pid):
            raise ValueError("Выберите пресет Media.")
        return {"asset_id": ident, "preset": preset}
    if name == "media":
        data = previous["asset"]
        preset = data["preset"]
        return {"media_result_id": media.process(db, pid, data["asset_id"], preset, media.profiles(db, pid)[preset])}
    if name == "reviews":
        available = {row["id"] for row in reviews.queue(db, pid)
                     if not row["revision"] or row["revision"]["state"] == "draft"}
        return {"review_ids": _selection(params, "review_ids", available)}
    if name == "review_task":
        return {"review_task_id": reviews.create(db, pid, previous["reviews"]["review_ids"])}
    if name == "review_complete":
        for rid in previous["reviews"]["review_ids"]:
            head = next(iter(reviews.history(db, pid, rid)), None)
            if not head or head["state"] not in {"approved", "handled", "dismissed"}:
                raise ValueError(f"В рабочем месте отзывов примите решение по отзыву №{rid}.")
        return previous["review_task"]
    if name == "due":
        return {"monitors": actions.collect(db, pid)[2]}
    if name == "monitoring":
        current = {row["id"]: row for row in actions.collect(db, pid)[2]}
        blocked = [row for row in previous["due"]["monitors"] if row["id"] in current
                   and row["last_observed"] == current[row["id"]]["last_observed"]]
        if blocked:
            raise ValueError("Сначала запустите проверки в Watch и сохраните новые наблюдения.")
        return {"updated_monitors": [row["id"] for row in previous["due"]["monitors"]]}
    raise ValueError("Неизвестный шаг.")


def advance(db, pid, ident, name, params):
    failure = None
    with registry.atomic(db):
        common.lock(db)
        run = get(db, pid, ident)
        steps = {row["name"]: row for row in run["steps"]}
        if name not in steps:
            raise ValueError("Шаг не найден в сценарии.")
        step = steps[name]
        if step["state"] == "done":
            return step["result"]
        if run["state"] != "open" or any(steps[key]["state"] != "done" for key in step["dependencies"]):
            raise ValueError("Сначала завершите предыдущий шаг и возобновите сценарий.")
        try:
            with registry.atomic(db):
                result = _run_step(db, pid, name, params, {key: item["result"] for key, item in steps.items()})
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            failure = str(error)
            db.execute("UPDATE automation_steps SET state='error',error=? WHERE project_id=? AND run_id=? AND name=?",
                       (failure, pid, ident, name))
            common.event(db, pid, "run", ident, "error", {"step": name, "message": failure})
        else:
            db.execute("""UPDATE automation_steps SET state='done',result=?,error=NULL
                WHERE project_id=? AND run_id=? AND name=?""", (json_text(result), pid, ident, name))
            if all(key == name or item["state"] == "done" for key, item in steps.items()):
                db.execute("UPDATE automation_runs SET state='done' WHERE project_id=? AND id=?", (pid, ident))
            common.event(db, pid, "run", ident, "completed_step", {"step": name, "result": result})
    if failure is not None:
        raise ValueError(failure)
    return result
