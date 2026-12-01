"""Bounded CSV, XLSX and JSON import with whole-document preview."""

import csv
import io
import json
from datetime import date, datetime
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook

from coce_echo.discovery import registry
from . import storage

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10000
HEADERS = {
    "metrics": ({"platform", "metric", "value", "unit", "period_start", "period_end", "source"},
                {"organization_id", "source_id"}),
    "positions": ({"keyword_id", "platform", "result_type", "region", "device", "observed_on",
                   "position", "found_url", "method", "source"}, {"organization_id"}),
}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON: поле {key} повторяется.")
        result[key] = value
    return result


def _decode(raw):
    if isinstance(raw, str):
        if len(raw.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Файл превышает 5 МиБ.")
        return raw
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise ValueError("Файл превышает 5 МиБ.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1251")
        except UnicodeDecodeError as error:
            raise ValueError("Используйте UTF-8 или Windows-1251.") from error


def _tabular(raw, filename, kind):
    required, optional = HEADERS[kind]
    if filename.lower().endswith(".csv"):
        text = _decode(raw)
        first = next((line for line in text.splitlines() if line.strip()), "")
        delimiter = max((",", ";", "\t"), key=first.count)
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter, strict=True)
        headers = reader.fieldnames or []
        if len(headers) != len(set(headers)) or not required.issubset(headers) or set(headers) - required - optional:
            raise ValueError(f"CSV: нужны заголовки {', '.join(sorted(required))}; неизвестные и повторные запрещены.")
        try:
            rows = list(reader)
        except csv.Error as error:
            raise ValueError(f"Ошибка CSV: {error}.") from error
        if any(None in row or any(value is None for value in row.values()) for row in rows):
            raise ValueError("CSV: число полей строки не совпадает с заголовком.")
    else:
        if not isinstance(raw, bytes):
            raise ValueError("XLSX должен быть файлом.")
        try:
            with ZipFile(io.BytesIO(raw)) as archive:
                if sum(info.file_size for info in archive.infolist()) > 40 * 1024 * 1024:
                    raise ValueError("Распакованный XLSX превышает 40 МиБ.")
            book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            try:
                sheet = book.worksheets[0]
                if (sheet.max_row or 0) > MAX_ROWS + 1 or (sheet.max_column or 0) > 50:
                    raise ValueError("Лист XLSX превышает лимит строк или столбцов.")
                iterator = sheet.iter_rows(values_only=True)
                headers = list(next(iterator, ()))
                if len(headers) != len(set(headers)) or not required.issubset(headers) or set(headers) - required - optional:
                    raise ValueError(f"XLSX: нужны заголовки {', '.join(sorted(required))}.")
                rows = [dict(zip(headers, values)) for values in iterator if any(value is not None for value in values)]
            finally:
                book.close()
        except (BadZipFile, KeyError, IndexError, OSError) as error:
            raise ValueError("Не удалось прочитать XLSX.") from error
    if len(rows) > MAX_ROWS:
        raise ValueError("Максимум 10 000 наблюдений.")
    for row in rows:
        for key, value in list(row.items()):
            if isinstance(value, (date, datetime)):
                row[key] = value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
        for key in ("organization_id", "source_id", "keyword_id"):
            if key in row and row[key] not in (None, ""):
                try:
                    row[key] = int(row[key])
                except (ValueError, TypeError) as error:
                    raise ValueError(f"{key} должен быть целым ID.") from error
    return rows


def _rows(raw, filename, kind):
    if kind not in HEADERS:
        raise ValueError("Выберите метрики или поисковые позиции.")
    if filename.lower().endswith(".json") or filename == "":
        try:
            document = json.loads(_decode(raw), object_pairs_hook=_unique)
        except json.JSONDecodeError as error:
            raise ValueError(f"Ошибка JSON: строка {error.lineno}, столбец {error.colno}: {error.msg}.") from error
        if not isinstance(document, dict) or set(document) != {"schema_version", "kind", "observations"}:
            raise ValueError("JSON требует schema_version, kind и observations.")
        if document["schema_version"] != "0.9" or document["kind"] != kind:
            raise ValueError("Ожидается формат Watch 0.9 выбранного вида наблюдений.")
        rows = document["observations"]
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise ValueError("observations должен быть массивом до 10 000 записей.")
        return rows
    if filename.lower().endswith((".csv", ".xlsx")):
        if isinstance(raw, bytes) and len(raw) > MAX_BYTES:
            raise ValueError("Файл превышает 5 МиБ.")
        return _tabular(raw, filename, kind)
    raise ValueError("Поддерживаются только CSV, XLSX и JSON.")


def preview(db, pid, raw, filename, kind):
    parsed = _rows(raw, filename, kind)
    prepare = storage.prepare_metric if kind == "metrics" else storage.prepare_position
    table = "watch_metrics" if kind == "metrics" else "watch_positions"
    existing = {row["fingerprint"] for row in db.execute(f"SELECT fingerprint FROM {table} WHERE project_id=?", (pid,))}
    seen = set()
    result = []
    for number, item in enumerate(parsed, 1):
        try:
            values = prepare(db, pid, item)
        except ValueError as error:
            raise ValueError(f"Строка {number}: {error}") from error
        fingerprint = values["fingerprint"]
        reason = ("Уже сохранено в проекте" if fingerprint in existing else
                  "Повторяется в файле" if fingerprint in seen else "")
        result.append({"number": number, "data": values, "action": "skip" if reason else "create", "reason": reason})
        seen.add(fingerprint)
    return {"kind": kind, "rows": result, "created": sum(row["action"] == "create" for row in result),
            "skipped": sum(row["action"] == "skip" for row in result)}


def apply(db, pid, raw, filename, kind):
    with registry.atomic(db):
        plan = preview(db, pid, raw, filename, kind)
        add = storage.add_metric if kind == "metrics" else storage.add_position
        for row in plan["rows"]:
            if row["action"] == "create":
                data = {key: value for key, value in row["data"].items() if key != "fingerprint"}
                add(db, pid, data)
    return plan
