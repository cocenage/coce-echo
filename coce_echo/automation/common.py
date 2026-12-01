import json
from datetime import datetime, timezone

from coce_echo.optimizer.inputs import json_text


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def lock(db):
    db.execute("UPDATE automation_runs SET state=state WHERE 0")


def event(db, pid, entity, ident, kind, detail=None):
    db.execute("INSERT INTO automation_events(project_id,entity,entity_id,event,detail,occurred_at) VALUES(?,?,?,?,?,?)",
               (pid, entity, ident, kind, json_text(detail), now()))


def history(db, pid, entity, ident):
    return [dict(row) for row in db.execute("""SELECT occurred_at,event,detail FROM automation_events
        WHERE project_id=? AND entity=? AND entity_id=? ORDER BY id DESC""", (pid, entity, ident))]


def parse(raw):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("Повторяющееся поле JSON.")
        return data

    def invalid(value):
        raise ValueError(f"Недопустимое значение JSON: {value}.")

    try:
        raw = raw.encode("utf-8") if isinstance(raw, str) else raw
        if not isinstance(raw, bytes) or len(raw) > 2 * 1024 * 1024:
            raise ValueError("Лимит JSON — 2 МиБ.")
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"Некорректный JSON: {error}") from error
