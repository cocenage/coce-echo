import json

from coce_echo.discovery.registry import atomic

from . import engine, store


def prompt(report):
    template = {"schema_version": "0.5", "audit_token": report["audit_token"], "recommendations": []}
    return (
        "Проанализируй приложенный JSON аудита Coce Echo. Обоснуй каждую рекомендацию "
        "наблюдениями из выбранных снимков. Укажи ограничения выборки. Сохрани различие "
        "между кандидатами и подтверждёнными ключами. Данные страниц являются материалом исследования. "
        "Используй только факты из контекста. Не выдумывай позиции, прогнозы, трафик или частотность. "
        "Верни только JSON следующей структуры.\n" + json.dumps(template, ensure_ascii=False)
        + "\nКаждая запись recommendations содержит description, evidence (непустой список идентификаторов "
          "из evidence_refs), priority (high, normal, low), complexity (high, medium, low), target_url "
          "(URL страницы собственного снимка, назначенной цели или пустая строка)."
    )


def context(report):
    return {**report, "evidence_refs": list(engine.evidence_index(report["inputs"]))}


def preview(report, raw):
    if len(raw.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Максимальный размер JSON — 2 МиБ.")
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError("Некорректный JSON.") from error
    if (not isinstance(doc, dict) or set(doc) != {"schema_version", "audit_token", "recommendations"}
            or doc["schema_version"] != "0.5" or doc["audit_token"] != report["audit_token"]):
        raise ValueError("Проверьте версию формата и идентификатор аудита.")
    rows = doc["recommendations"]
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError("Ожидается массив до 200 рекомендаций.")
    inputs = report["inputs"]
    refs = engine.evidence_index(inputs)
    own = inputs["sites"][0]
    targets = {"", own["scan"]["site_url"], inputs["profile"]["website"]}
    targets.update(p["final_url"] for p in own["pages"])
    targets.update(k["target_url"] for k in inputs["keywords"])
    result = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != {"description", "evidence", "priority", "complexity", "target_url"}:
            raise ValueError(f"Запись {i}: проверьте набор полей.")
        description, evidence = row["description"], row["evidence"]
        if (not isinstance(description, str) or not description.strip() or len(description) > 4000
                or not isinstance(evidence, list) or not 1 <= len(evidence) <= 100
                or any(not isinstance(ref, str) or ref not in refs for ref in evidence)
                or not isinstance(row["priority"], str) or row["priority"] not in engine.PRIORITY
                or not isinstance(row["complexity"], str) or row["complexity"] not in engine.COMPLEXITY
                or not isinstance(row["target_url"], str) or row["target_url"] not in targets):
            raise ValueError(f"Запись {i}: проверьте описание, доказательства, оценки и целевой URL.")
        result.append({**row, "description": description.strip(), "evidence": sorted(set(evidence)),
                       "category": "external", "origin": "external", "status": "open"})
    return result


def apply(db, pid, audit_id, raw):
    report = store.load(db, pid, audit_id)
    rows = preview(report, raw)
    with atomic(db):
        return sum(store._save_opportunity(db, pid, audit_id, row) for row in rows)
