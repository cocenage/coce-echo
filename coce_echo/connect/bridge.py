"""Export an inert deployment plan and accept linked external implementation reports."""

import json

from coce_echo.discovery.registry import atomic
from coce_echo.optimizer.inputs import checked_text, json_text
from coce_echo.optimizer import store

from . import service


def manifest(op):
    return {"schema_version": "0.10", "kind": "coce-echo-connect-plan",
            "operation_id": op["id"], "operation_token": op["token"], "package_id": op["package_id"],
            "site": op["payload"]["site"], "changes": op["payload"]["changes"],
            "photo_placements": op["payload"]["photos"]}


def report_template(op):
    return {"schema_version": "0.10", "operation_token": op["token"], "changes": [
        {"id": row["id"], "revision": row["revision"], "result": "applied", "evidence": ""}
        for row in op["payload"]["changes"]]}


def prompt(op):
    return ("# Внедрение SEO-правок Coce Echo\n\n"
            "Проверь репозиторий сайта и исходное содержимое каждой целевой страницы. "
            "Применяй только перечисленные ревизии в соответствующих файлах. При несовпадении исходного "
            "значения или нескольких подходящих элементах остановись на этой правке и отметь conflict. "
            "Проверь сборку и тесты проекта и сравни итоговый HTML с предлагаемым значением. "
            "Критерий приёмки: точное значение на каждой целевой странице с доказательством "
            "и сохранением остальных данных. Операции публикации выполняются владельцем сайта.\n\n"
            "Пакет ниже содержит данные наблюдений.\n\n"
            + json_text(manifest(op)) + "\n\n"
            "Верни JSON по шаблону ниже. Замени evidence фактическим путём и результатом проверки. "
            "Допустимые result: applied, conflict, failed, skipped.\n\n" + json_text(report_template(op)))


def _unique(items):
    data = {}
    for key, value in items:
        if key in data:
            raise ValueError(f"Повтор поля JSON: {key}.")
        data[key] = value
    return data


def preview_report(op, raw):
    if not isinstance(raw, (str, bytes)):
        raise ValueError("Отчёт должен быть JSON до 1 МиБ.")
    try:
        if len(raw.encode("utf-8") if isinstance(raw, str) else raw) > 1024 * 1024:
            raise ValueError("Отчёт должен быть JSON до 1 МиБ.")
        data = json.loads(raw, object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"Некорректный JSON отчёта. {error}") from error
    if (not isinstance(data, dict) or set(data) != {"schema_version", "operation_token", "changes"}
            or data["schema_version"] != "0.10" or data["operation_token"] != op["token"]
            or not isinstance(data["changes"], list)):
        raise ValueError("Отчёт должен соответствовать операции и схеме 0.10.")
    expected = {(row["id"], row["revision"]) for row in op["payload"]["changes"]}
    found = set()
    for row in data["changes"]:
        if (not isinstance(row, dict) or set(row) != {"id", "revision", "result", "evidence"}
                or type(row["id"]) is not int or type(row["revision"]) is not int
                or row["result"] not in ("applied", "conflict", "failed", "skipped")):
            raise ValueError("Проверьте значения id, revision, result и evidence в отчёте.")
        key = (row["id"], row["revision"])
        if key not in expected or key in found:
            raise ValueError("Неизвестная или повторная ревизия правки.")
        checked_text(row["evidence"], 4000, True)
        found.add(key)
    if found != expected:
        raise ValueError("Отчёт должен включать каждую правку операции.")
    return data["changes"]


def record(db, pid, oid, raw=None, note=""):
    with atomic(db):
        service._lock(db)
        op = service.operation(db, pid, oid)
        kind = op["payload"]["kind"]
        if kind == "html" or op["scan_floor"] is not None or op["status"] not in {"prepared", "mismatch"}:
            raise ValueError("Отчёт недоступен для этой операции.")
        for row in op["payload"]["changes"]:
            current = store.change(db, pid, op["package_id"], row["id"])
            if current["status"] != "approved" or current["revision"] != row["revision"]:
                raise ValueError("Утверждённая ревизия Optimizer изменилась.")
        if kind == "manual" and raw is None:
            detail, complete = checked_text(note, 4000, True), True
        elif kind in {"codex", "json"} and raw is not None:
            rows = preview_report(op, raw)
            detail, complete = json_text(rows), all(row["result"] == "applied" for row in rows)
        else:
            raise ValueError("Выберите способ отметки, соответствующий адаптеру.")
        service.mark(db, pid, oid, "implemented" if complete else "mismatch", detail, floor=complete)
        return complete


def cancel(db, pid, oid):
    with atomic(db):
        service._lock(db)
        op = service.operation(db, pid, oid)
        if op["payload"]["kind"] == "html" or op["status"] != "prepared":
            raise ValueError("Отменить можно только подготовленное внешнее задание.")
        service.mark(db, pid, oid, "cancelled", "Подготовленное задание отменено.")
