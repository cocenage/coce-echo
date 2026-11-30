"""Validate local imports before modifying the semantic core."""

import csv
import json
import re
from io import BytesIO, StringIO
from zipfile import BadZipFile, ZipFile

from .analysis import normalize

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10000
HEADERS = {
    "phrase": {"фраза", "поисковая фраза", "запрос", "запросы", "ключевая фраза", "ключевое слово",
               "топ запросов", "похожие запросы", "phrase", "keyword", "query"},
    "frequency": {"частотность", "число запросов", "количество запросов", "запросов",
                  "число показов", "показов", "показы", "frequency", "impressions"},
    "region": {"регион", "region"},
}


def _read_table(raw, filename):
    if filename.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            with ZipFile(BytesIO(raw)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 40 * 1024 * 1024:
                    raise ValueError("Распакованный XLSX превышает 40 МиБ.")
            book = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            try:
                sheet = book.worksheets[0]
                if (sheet.max_column or 0) > 100 or (sheet.max_row or 0) > MAX_ROWS + 1:
                    raise ValueError("Слишком большой лист XLSX.")
                yield from sheet.iter_rows(values_only=True)
            finally:
                book.close()
        except (BadZipFile, KeyError, IndexError, OSError, SyntaxError) as error:
            raise ValueError("Не удалось прочитать XLSX.") from error
    elif filename.lower().endswith(".csv"):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = raw.decode("cp1251")
            except UnicodeDecodeError as error:
                raise ValueError("Используйте кодировку UTF-8 или Windows-1251.") from error
        first_line = next((line for line in text.splitlines() if line.strip()), "")
        delimiter = max((";", ",", "\t"), key=first_line.count)
        try:
            yield from csv.reader(StringIO(text.lstrip("\r\n")), delimiter=delimiter, strict=True)
        except csv.Error as error:
            raise ValueError("Не удалось прочитать CSV.") from error
    else:
        raise ValueError("Выберите CSV или XLSX.")


def wordstat(raw, filename, default_region=""):
    if len(raw) > MAX_BYTES:
        raise ValueError("Файл превышает 5 МиБ.")
    records = _read_table(raw, filename)
    try:
        header = [normalize(str(value or "")) for value in next(records, ())]
        columns = {}
        for key, names in HEADERS.items():
            matches = [i for i, value in enumerate(header) if value in names]
            if len(matches) > 1:
                raise ValueError(f"Несколько колонок соответствуют полю {key}.")
            if matches:
                columns[key] = matches[0]
        if "phrase" not in columns:
            raise ValueError("В первой строке нужна колонка «Фраза» или «Запрос».")
        result = []
        for number, record in enumerate(records, 2):
            if number > MAX_ROWS + 1:
                raise ValueError("В файле больше 10 000 строк данных.")
            if all(value is None or value == "" for value in record):
                continue
            values = {key: record[index] if index < len(record) else None for key, index in columns.items()}
            phrase = values["phrase"]
            if not isinstance(phrase, str) or not phrase.strip():
                raise ValueError(f"Строка {number}: отсутствует фраза.")
            freq = values.get("frequency")
            if freq is not None and freq != "":
                freq = re.sub(r"\s+", "", str(freq))
                if not re.fullmatch(r"[0-9]{1,19}", freq) or int(freq) > 2**63 - 1:
                    raise ValueError(f"Строка {number}: частотность должна быть целым неотрицательным числом.")
                freq = int(freq)
            else:
                freq = None
            result.append({"phrase": phrase, "frequency": freq, "region": str(values.get("region") or default_region)})
        return result
    finally:
        records.close()


def chatgpt(raw):
    if len(raw.encode("utf-8")) > MAX_BYTES:
        raise ValueError("JSON превышает 5 МиБ.")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError("Некорректный JSON.") from error
    if (not isinstance(payload, dict) or set(payload) != {"schema_version", "keywords"}
            or payload["schema_version"] != "0.4" or not isinstance(payload["keywords"], list)
            or len(payload["keywords"]) > MAX_ROWS):
        raise ValueError("Ожидается JSON Semantic 0.4 с массивом keywords до 10 000 записей.")
    for row in payload["keywords"]:
        if (not isinstance(row, dict) or set(row) - {"phrase", "region"}
                or not isinstance(row.get("phrase"), str) or not isinstance(row.get("region", ""), str)):
            raise ValueError("Для кандидата укажите phrase и при необходимости region.")
    return payload["keywords"]


def export_csv(keys, clusters):
    file = StringIO()
    fields = ["phrase", "normalized", "original", "source", "source_ref", "received_at", "frequency",
              "region", "cluster", "priority", "intent", "status", "target_url"]
    writer = csv.DictWriter(file, fieldnames=fields)
    writer.writeheader()
    for key in keys:
        for evidence in key["evidence"]:
            row = {field: key.get(field, evidence.get(field, "")) for field in fields}
            row["original"] = evidence["phrase"]
            row["cluster"] = clusters.get(key["cluster_id"], "")
            writer.writerow({field: "'" + value if isinstance(value, str)
                             and value.lstrip().startswith(("=", "+", "-", "@")) else value
                             for field, value in row.items()})
    return file.getvalue().encode("utf-8-sig")
