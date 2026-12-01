"""Confirmed facts, observed platform profiles and genuine review imports."""
import csv
import json
from io import StringIO

from coce_echo.discovery.normalization import normalize_url, text_key
from coce_echo.discovery.registry import atomic

PLATFORMS = {
    "website": "Сайт", "yandex": "Яндекс Карты", "doublegis": "2ГИС",
    "google": "Google Business Profile", "directory": "Городские справочники", "social": "Социальные сети",
}
FACTS = {"name": "Название", "address": "Адрес", "phone": "Телефон", "hours": "График",
         "services": "Услуги", "links": "Ссылки", "advantages": "Конкурентные преимущества",
         "contacts": "Другие подтверждённые контакты"}
BRAND = {"style": "Правила стиля", "signature": "Подпись", "aliases": "Альтернативные написания",
         "tone": "Тональность", "emoji": "Использование эмодзи", "forbidden": "Запрещённые формулировки",
         "examples": "Утверждённые примеры"}
LOCAL = {"name": "Название", "description": "Описание", "categories": "Категории",
         "services": "Услуги", "address": "Адрес", "phone": "Телефон", "hours": "График",
         "links": "Ссылки", "post": "Публикация", "photos": "Фотографии"}
WEBSITE = {
    "title": "Title", "description": "Meta Description", "h1": "H1", "h2": "H2", "h3": "H3",
    "content": "Основной контент", "alt": "ALT изображения", "internal_links": "Внутренние ссылки",
    "schema": "Schema.org / JSON-LD", "technical": "Техническое исправление", "landing": "Посадочная страница",
    "canonical": "Canonical",
}


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def checked_text(value, limit, required=False):
    if (not isinstance(value, str) or len(value) > limit or "\0" in value
            or any(0xD800 <= ord(char) <= 0xDFFF for char in value) or (required and not value.strip())):
        raise ValueError(f"Введите {'непустой ' if required else ''}текст длиной до {limit} символов.")
    return value.strip()


def settings(db, project_id, scope):
    row = db.execute("SELECT payload FROM optimizer_settings WHERE project_id=? AND scope=?",
                     (project_id, scope)).fetchone()
    return json.loads(row[0]) if row else {}


def save_settings(db, project_id, scope, values):
    fields = {"facts": FACTS, "brand": BRAND}.get(scope)
    if scope in PLATFORMS and scope != "website":
        fields = {**LOCAL, "url": "URL карточки"}
    if fields is None or set(values) - set(fields):
        raise ValueError("Неизвестное поле профиля.")
    values = {key: checked_text(value, 10000) for key, value in values.items()}
    if values.get("url"):
        normalize_url(values["url"])
    with atomic(db):
        db.execute("""INSERT INTO optimizer_settings VALUES(?,?,?) ON CONFLICT(project_id, scope)
                      DO UPDATE SET payload=excluded.payload""", (project_id, scope, json_text(values)))


def discrepancies(db, project_id):
    scopes = {"facts": "Подтверждённые факты", **{k: v for k, v in PLATFORMS.items() if k != "website"}}
    values = {label: settings(db, project_id, scope) for scope, label in scopes.items()}
    found = []
    for key in ("name", "address", "phone", "hours", "services", "links"):
        observed = {label: data[key] for label, data in values.items() if data.get(key)}
        normalized = set()
        for value in observed.values():
            if key == "phone":
                digits = "".join(char for char in value if char.isdecimal())
                normalized.add("7" + digits[1:] if len(digits) == 11 and digits.startswith("8") else digits)
            elif key in {"services", "links"}:
                normalized.add(tuple(sorted(text_key(part) for part in value.splitlines() if part.strip())))
            else:
                normalized.add(text_key(value))
        if len(normalized) > 1:
            found.append({"field": FACTS[key], **observed})
    return found


def reviews(db, project_id):
    return [dict(row) for row in db.execute(
        "SELECT * FROM optimizer_reviews WHERE project_id=? ORDER BY id DESC", (project_id,))]


def add_reviews(db, project_id, rows):
    prepared = []
    fields = {"platform", "reference", "author", "body"}
    for row in rows:
        if set(row) != fields or row["platform"] not in PLATFORMS or row["platform"] == "website":
            raise ValueError("Проверьте поля и площадку отзыва.")
        prepared.append((project_id, row["platform"], checked_text(row["reference"], 500, True),
                         checked_text(row["author"], 250), checked_text(row["body"], 10000, True)))
    with atomic(db):
        return sum(db.execute("""INSERT INTO optimizer_reviews(project_id, platform, reference, author, body)
                              VALUES(?,?,?,?,?) ON CONFLICT(project_id,platform,reference) DO NOTHING""", row).rowcount
                   for row in prepared)


def review_csv(raw):
    if len(raw.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Лимит CSV — 2 МиБ.")
    reader = csv.DictReader(StringIO(raw), strict=True)
    fields = {"platform", "reference", "author", "body"}
    try:
        if len(reader.fieldnames or []) != 4 or set(reader.fieldnames) != fields:
            raise ValueError("Колонки CSV: platform, reference, author, body.")
        return list(reader)
    except csv.Error as error:
        raise ValueError("Некорректный CSV отзывов.") from error
