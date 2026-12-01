"""One brand editor over confirmed Optimizer facts and communication settings."""

from coce_echo.discovery.registry import atomic
from coce_echo.optimizer import inputs

FACT_FIELDS = {"official_name": "name", "services": "services", "contacts": "contacts"}
STYLE_FIELDS = {"communication": "style", "signature": "signature", "aliases": "aliases", "tone": "tone",
                "emoji": "emoji", "forbidden": "forbidden", "examples": "examples"}
LABELS = {"official_name": "Официальное название", "aliases": "Альтернативные написания",
          "services": "Подтверждённые услуги", "contacts": "Контакты", "communication": "Правила общения",
          "tone": "Тональность", "signature": "Фирменная подпись", "emoji": "Использование эмодзи",
          "forbidden": "Запрещённые формулировки", "examples": "Примеры утверждённых текстов"}


def get(db, pid):
    facts, style = (inputs.settings(db, pid, scope) for scope in ("facts", "brand"))
    confirmed = {**facts, "contacts": facts.get("contacts", facts.get("phone", ""))}
    return {**{field: confirmed.get(key, "") for field, key in FACT_FIELDS.items()},
            **{field: style.get(key, "") for field, key in STYLE_FIELDS.items()}}


def save(db, pid, patch):
    if set(patch) - LABELS.keys():
        raise ValueError("Неизвестное поле бренда.")
    with atomic(db):
        for scope, fields in (("facts", FACT_FIELDS), ("brand", STYLE_FIELDS)):
            values = inputs.settings(db, pid, scope)
            values.update({key: patch[field] for field, key in fields.items() if field in patch})
            inputs.save_settings(db, pid, scope, values)
