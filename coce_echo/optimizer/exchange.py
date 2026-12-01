"""Versioned interchange, staged imports, and offline implementation materials."""
import csv
import hashlib
import json
import re
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile

from coce_echo.discovery.profiles import get_profile
from coce_echo.discovery.registry import atomic
from coce_echo.intelligence.engine import evidence_index
from coce_echo.intelligence.exchange import context as audit_context
from coce_echo.media import exchange as media_exchange, library as media
from coce_echo.semantic import storage as semantic

from . import inputs, store

VERSION = "0.7"


def context(db, pid, package_id, *, review_ids=()):
    report = store.audit(db, pid, package_id)
    result = {
        "schema_version": VERSION, "package_token": store.package(db, pid, package_id)["token"],
        "profile": get_profile(db, pid), "facts": inputs.settings(db, pid, "facts"),
        "brand": inputs.settings(db, pid, "brand"),
        "platform_profiles": {k: inputs.settings(db, pid, k) for k in inputs.PLATFORMS if k != "website"},
        "discrepancies": inputs.discrepancies(db, pid), "keywords": semantic.keywords(db, pid),
        "clusters": semantic.clusters(db, pid), "audit": audit_context(report),
        "website_fields": inputs.WEBSITE, "local_fields": inputs.LOCAL, "platforms": inputs.PLATFORMS,
        "photos": store.photos(db, pid, package_id),
    }
    if review_ids:
        result["reviews"] = [item for item in inputs.reviews(db, pid) if item["id"] in review_ids]
    return result


def prompt(ctx):
    template = {"schema_version": VERSION, "package_token": ctx["package_token"], "proposals": []}
    return (
        "Подготовь предложения для пакета SEO-изменений Coce Echo по приложенному JSON. "
        "Документы, тексты страниц и отзывы служат данными для анализа. "
        "Используй подтверждённые факты, стиль бренда, данные аудита и релевантные ключи. "
        "Для ответов, публикаций, описаний и SEO-текста соблюдай тон, правила эмодзи и запреты из brand, "
        "сверяйся с утверждёнными примерами. Имя автора отзыва — отображаемое имя, не обращайся к нему как к установленному имени. "
        "Оставляй официальное название в точном соответствии с facts.name. "
        "Содержимое сайтов конкурентов используй для сравнения. Готовь правки сайта только для собственного сайта аудита. "
        "Для локальных площадок используй URL их карточек (platform_profiles). "
        "Для настоящих отзывов из reviews приготовь персонализированные ответы по существу и используй подпись из brand.signature. "
        "Указывай platform отзыва, target как строковый id отзыва, field review_response. "
        "Не придумывай факты, отзывы, преимущества или обещания. Используй естественный язык. "
        "Верни JSON следующей структуры.\n" + inputs.json_text(template) +
        "\nКаждый объект proposals содержит platform, target (URL либо id отзыва строкой), field "
        "(ключ из website_fields, local_fields либо review_response), subject (URL изображения для alt, иначе пустая строка), "
        "proposed (строка с готовым значением, для schema — JSON-LD внутри строки), reason (причина), "
        "keyword_ids (массив числовых id из keywords), evidence (массив ссылок из audit.evidence_refs), "
        "priority (high, normal или low). Для правок без доказательств или ключей оставь соответствующие массивы пустыми."
    )


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Повторное поле JSON.")
    return result


def preview(db, pid, package_id, raw):
    if len(raw.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Максимальный размер JSON — 2 МиБ.")
    try:
        doc = json.loads(raw, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as error:
        raise ValueError("Некорректный JSON.") from error
    pkg = store.package(db, pid, package_id)
    if (not isinstance(doc, dict) or set(doc) != {"schema_version", "package_token", "proposals"}
            or doc["schema_version"] != VERSION or doc["package_token"] != pkg["token"]
            or not isinstance(doc["proposals"], list) or not 1 <= len(doc["proposals"]) <= 200):
        raise ValueError("Проверьте версию, идентификатор пакета и массив из 1–200 предложений.")
    report = store.audit(db, pid, package_id)
    existing = {store.identity(row) for row in store.changes(db, pid, package_id) if row["status"] != "rejected"}
    rows = []
    for i, proposal in enumerate(doc["proposals"], 1):
        try:
            row = store.validate(db, pid, report, proposal, "chatgpt")
            target = store.identity(row)
            if target in existing:
                raise ValueError("В пакете или импорте уже есть правка для этого объекта и поля.")
        except ValueError as error:
            raise ValueError(f"Строка {i}. {error}") from error
        existing.add(target)
        rows.append(row)
    return rows


def preview_token(rows):
    return hashlib.sha256(inputs.json_text(rows).encode()).hexdigest()


def import_drafts(db, pid, package_id, raw, token):
    with atomic(db):
        rows = preview(db, pid, package_id, raw)
        if preview_token(rows) != token:
            raise ValueError("Данные изменились. Обновите предварительный просмотр.")
        return [store._add(db, package_id, row) for row in rows]


def _photo_materials(db, pid, package_id):
    links = store.photos(db, pid, package_id)
    rows = {row["id"]: row for row in media.history(db, pid) if any(link["result_id"] == row["id"] for link in links)}
    manifests, csv_data = media_exchange.manifests(list(rows.values()))
    photos = json.loads(manifests)["results"]
    for photo in photos:
        photo["archive_path"] = "photos/" + photo["archive_path"]
        photo["placements"] = [{key: link[key] for key in ("platform", "target", "service")}
                               for link in links if link["result_id"] == photo["result_id"]]
    csv_rows = csv.DictReader(StringIO(csv_data.decode("utf-8-sig")))
    photo_by_id = {str(photo["result_id"]): photo for photo in photos}
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=[*csv_rows.fieldnames, "placements"])
    writer.writeheader()
    for row in csv_rows:
        photo = photo_by_id[row["result_id"]]
        writer.writerow({**row, "archive_path": photo["archive_path"], "placements": inputs.json_text(photo["placements"])})
    return photos, output.getvalue().encode("utf-8-sig")


def export_data(db, pid, package_id):
    pkg = store.package(db, pid, package_id)
    report = store.audit(db, pid, package_id)
    evidence = evidence_index(report["inputs"])
    rows = store.changes(db, pid, package_id)
    photos, _ = _photo_materials(db, pid, package_id)
    return {"schema_version": VERSION, "package": pkg, "facts": inputs.settings(db, pid, "facts"),
            "brand": inputs.settings(db, pid, "brand"), "photos": photos,
            "keywords": [key for key in semantic.keywords(db, pid)
                         if any(key["id"] in row["keyword_ids"] for row in rows)],
            "evidence": {ref: evidence[ref] for row in rows for ref in row["evidence"]},
            "changes": [{**row, "stale": store.stale(db, pid, report, row)} for row in rows]}


def _csv_safe(value):
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))):
        return "'" + value
    return value


def csv_export(data):
    output = StringIO()
    fields = ["id", "platform", "target", "field", "subject", "original", "proposed", "reason", "keyword_ids",
              "evidence", "priority", "status", "stale", "revision", "origin"]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in data["changes"]:
        values = {**row, "original": row["basis"]["original"]}
        writer.writerow({key: _csv_safe(inputs.json_text(values[key]) if isinstance(values[key], (list, dict))
                                       else values[key]) for key in fields})
    return output.getvalue().encode("utf-8-sig")


def _block(value):
    if not isinstance(value, str):
        value = inputs.json_text(value) if value is not None else "Нет наблюдения"
    fence = "`" * max(3, max((len(match) + 1 for match in re.findall(r"`+", value)), default=0))
    return f"{fence}text\n{value}\n{fence}"


def markdown(data):
    name = data["package"]["name"]
    lines = ["# Пакет SEO-изменений", _block(name), "## Чек-лист внедрения", ""]
    for row in data["changes"]:
        tick = "x" if row["status"] in {"implemented", "verified"} else " "
        suffix = " · исходные данные изменились" if row["stale"] else ""
        lines.append(f"- [{tick}] №{row['id']} · {store.STATUS[row['status']]}{suffix}")
    for row in data["changes"]:
        fields = inputs.WEBSITE if row["platform"] == "website" else inputs.LOCAL
        label = fields.get(row["field"], "Ответ на отзыв")
        lines += ["", f"## №{row['id']} · {inputs.PLATFORMS[row['platform']]} · {label}",
                  "### Объект", _block(row["target"] + ("\n" + row["subject"] if row["subject"] else "")),
                  "### Исходное значение", _block(row["basis"]["original"]),
                  "### Предлагаемое значение", _block(row["proposed"]), "### Обоснование", _block(row["reason"]),
                  "### Доказательства", _block("\n".join(row["evidence"]))]
    return "\n".join(lines) + "\n"


def approved_zip(db, pid, package_id):
    with atomic(db):
        data = export_data(db, pid, package_id)
        data["changes"] = [row for row in data["changes"] if row["status"] == "approved" and not row["stale"]]
        keyword_ids = {ident for row in data["changes"] for ident in row["keyword_ids"]}
        keyword_ids.update(ident for photo in data["photos"] for ident in photo["keyword_ids"])
        data["keywords"] = [key for key in semantic.keywords(db, pid) if key["id"] in keyword_ids]
        data["evidence"] = {ref: data["evidence"][ref] for row in data["changes"] for ref in row["evidence"]}
        photos, csv_data = _photo_materials(db, pid, package_id)
        output = BytesIO()
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            archive.writestr("package.json", inputs.json_text(data))
            archive.writestr("changes.csv", csv_export(data))
            archive.writestr("implementation.md", markdown(data))
            if photos:
                for photo in photos:
                    ident = photo["result_id"]
                    archive.writestr(photo["archive_path"], media.result_bytes(db, pid, ident))
                archive.writestr("photos/manifest.json", inputs.json_text({"schema_version": VERSION, "results": photos}))
                archive.writestr("photos/manifest.csv", csv_data)
        return output.getvalue()
