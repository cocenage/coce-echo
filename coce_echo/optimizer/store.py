"""Local changes retain their source observations and append-only revisions."""
import json
from uuid import uuid4

from coce_echo.crawler import storage as crawl
from coce_echo.discovery.normalization import normalize_url, text_key
from coce_echo.discovery.registry import atomic
from coce_echo.intelligence import engine, store as intelligence
from coce_echo.media import library as media
from coce_echo.semantic import storage as semantic

from . import inputs

STATUS = {"draft": "Черновик", "review": "На проверке", "approved": "Утверждено",
          "rejected": "Отклонено", "implemented": "Внедрено", "verified": "Проверено"}
NEXT = {"draft": ("review", "rejected"), "review": ("approved", "rejected", "draft"),
        "approved": ("review", "implemented"), "rejected": ("draft",),
        "implemented": ("verified",), "verified": ()}
PRIORITY = engine.PRIORITY
FIELDS = {"platform", "target", "field", "subject", "proposed", "reason", "keyword_ids", "evidence", "priority"}


def packages(db, pid):
    return [dict(row) for row in db.execute(
        "SELECT * FROM optimizer_packages WHERE project_id=? ORDER BY id DESC", (pid,))]


def package(db, pid, package_id):
    row = db.execute("SELECT * FROM optimizer_packages WHERE project_id=? AND id=?", (pid, package_id)).fetchone()
    if row is None:
        raise ValueError("Пакет не найден в проекте.")
    return dict(row)


def create(db, pid, audit_id, name):
    name = inputs.checked_text(name, 250, True)
    with atomic(db):
        intelligence.load(db, pid, audit_id)
        return db.execute("INSERT INTO optimizer_packages(project_id,audit_id,name,token) VALUES(?,?,?,?)",
                          (pid, audit_id, name, uuid4().hex)).lastrowid


def audit(db, pid, package_id):
    return intelligence.load(db, pid, package(db, pid, package_id)["audit_id"])


def _unpack(row):
    result = dict(row)
    result.update(json.loads(result.pop("payload")))
    return result


def changes(db, pid, package_id):
    package(db, pid, package_id)
    return [_unpack(row) for row in db.execute(
        "SELECT * FROM optimizer_changes WHERE package_id=? ORDER BY id", (package_id,))]


def change(db, pid, package_id, change_id):
    package(db, pid, package_id)
    row = db.execute("SELECT * FROM optimizer_changes WHERE package_id=? AND id=?", (package_id, change_id)).fetchone()
    if row is None:
        raise ValueError("Изменение не найдено в пакете.")
    return _unpack(row)


def history(db, pid, package_id, change_id):
    change(db, pid, package_id, change_id)
    return [_unpack(row) for row in db.execute(
        "SELECT * FROM optimizer_history WHERE change_id=? ORDER BY revision DESC", (change_id,))]


def _url_key(url):
    try:
        return normalize_url(url)
    except ValueError:
        return ""


def _own(report):
    return next(site for site in report["inputs"]["sites"] if site["role"] == "own")


def _observations(db, pid, report, *, technical=False):
    own = _own(report)
    # Only observations of this site count. A scan that never visited a URL supplies no new observation.
    from coce_echo.crawler.extract import same_site

    rows = db.execute("""SELECT p.*, s.site_url FROM crawl_pages p JOIN crawl_scans s ON s.id=p.scan_id
                            AND s.project_id=p.project_id WHERE p.project_id=?
                            AND s.status IN ('completed','partial','cancelled','failed')
                            AND s.id>?
                            AND (p.status_code BETWEEN 200 AND 299 OR p.status_code IN (404,410)
                                 OR (? AND p.status_code>=400))
                            ORDER BY s.id DESC, p.id DESC""",
                          (pid, own["scan"]["id"], technical))
    for row in rows:
        if same_site(own["scan"]["site_url"], row["site_url"]):
            yield row


def _observed_page(db, pid, report, target, current, *, technical=False):
    if current:
        for row in _observations(db, pid, report, technical=technical):
            if target in (_url_key(row["url"]), _url_key(row["final_url"])):
                return {**row, "data": json.loads(row["data"])}
    return next((page for page in _own(report)["pages"]
                 if target in (_url_key(page["url"]), _url_key(page["final_url"]))), None)


def _page_value(page, field, subject):
    if page is None:
        return None
    data = page["data"]
    if field == "landing":
        return {"status": page["status_code"], "title": data.get("title")}
    if field == "technical":
        return {"status": page["status_code"], "final_url": page["final_url"],
                **{key: data.get(key) for key in ("canonical", "meta_robots", "x_robots_tag", "warnings")}}
    if field in ("h1", "h2", "h3"):
        return (data.get("headings") or {}).get(field)
    if field == "alt":
        for image in data.get("images") or []:
            if _url_key(image["url"]) == subject:
                return {"alt": image.get("alt")}
        return None
    return data.get({"content": "text", "schema": "structured_data"}.get(field, field))


def source(db, pid, report, row, current=False):
    platform, field, target = row["platform"], row["field"], row["target"]
    if field == "review_response":
        review = db.execute("SELECT id,reference,author,body FROM optimizer_reviews WHERE project_id=? AND id=? AND platform=?",
                            (pid, int(target), platform)).fetchone()
        if review is None:
            raise ValueError("Отзыв не найден в проекте.")
        return {"original": None, "context": {"review": dict(review), "brand": inputs.settings(db, pid, "brand")}}
    if platform == "website":
        page = _observed_page(db, pid, report, target, current, technical=field in {"technical", "landing"})
        original = _page_value(page, field, row["subject"])
        anchor = _own(report)["scan"]
        if field == "technical" and target == _url_key(anchor["site_url"]):
            scan = crawl.get_scan(db, pid, page["scan_id"]) if current and page and "scan_id" in page else anchor
            original = {**(original or {}), "scan_notes": scan["notes"]}
        return {"original": original,
                "context": {"page_ref": f'scan:{page.get("scan_id", anchor["id"])}/page:{page["id"]}' if page else None}}
    observed = inputs.settings(db, pid, platform)
    facts = inputs.settings(db, pid, "facts")
    return {"original": observed.get(field),
            "context": {"profile_url": observed.get("url", ""), "fact": facts.get(field)}}


def _same_source(left, right):
    return (left["original"] == right["original"] and
            {k: v for k, v in left["context"].items() if k != "page_ref"} ==
            {k: v for k, v in right["context"].items() if k != "page_ref"})


def stale(db, pid, report, row):
    return not _same_source(row["basis"], source(db, pid, report, row, current=True))


def _references(values, value_type, allowed):
    if not isinstance(values, list) or len(values) > 100 or any(
            type(value) is not value_type or value not in allowed for value in values):
        raise ValueError("Проверьте идентификаторы ключей и доказательств.")
    return sorted(set(values))


def validate(db, pid, report, payload, origin, current=False):
    if not isinstance(payload, dict) or set(payload) != FIELDS:
        raise ValueError("Проверьте поля изменения.")
    row = {key: inputs.checked_text(payload[key], 40000 if key == "proposed" else 4000, key not in {"subject", "proposed"})
           for key in FIELDS - {"evidence", "keyword_ids"}}
    platform, field = row["platform"], row["field"]
    if platform not in inputs.PLATFORMS or row["priority"] not in PRIORITY:
        raise ValueError("Проверьте площадку и приоритет.")
    allowed = inputs.WEBSITE if platform == "website" else {**inputs.LOCAL, "review_response": "Ответ на отзыв"}
    if field not in allowed:
        raise ValueError("Поле недоступно для этой площадки.")
    if not row["proposed"] and field != "alt":
        raise ValueError("Введите предлагаемое значение.")
    row["evidence"] = _references(payload["evidence"], str, engine.evidence_index(report["inputs"]))
    keyword_ids = {key["id"] for key in semantic.keywords(db, pid)}
    row["keyword_ids"] = _references(payload["keyword_ids"], int, keyword_ids)
    if field == "review_response":
        if not row["target"].isascii() or not row["target"].isdigit() or len(row["target"]) > 18:
            raise ValueError("Цель ответа — номер импортированного отзыва.")
        row["target"] = str(int(row["target"]))
    else:
        row["target"] = normalize_url(row["target"])
    if platform == "website":
        if engine.host(row["target"]) != engine.host(_own(report)["scan"]["site_url"]):
            raise ValueError("Цель должна принадлежать собственному сайту из аудита.")
    elif field != "review_response":
        profile_url = inputs.settings(db, pid, platform).get("url")
        if not profile_url or row["target"] != normalize_url(profile_url):
            raise ValueError("Укажите URL карточки в профиле площадки и используйте его как цель.")
    row["subject"] = normalize_url(row["subject"]) if field == "alt" else ""
    if field == "canonical":
        from coce_echo.crawler.transport import checked_url
        row["proposed"] = checked_url(row["proposed"])
    if field == "name":
        official = inputs.settings(db, pid, "facts").get("name")
        if not official or " ".join(row["proposed"].split()).casefold() != " ".join(official.split()).casefold():
            raise ValueError("Название должно совпадать с подтверждённым названием организации.")
        row["proposed"] = official
    if field == "schema":
        try:
            schema = json.loads(row["proposed"])
            objects = schema if isinstance(schema, list) else [schema]
            if not objects or any(not isinstance(item, dict) or not item for item in objects):
                raise ValueError
            inputs.json_text(schema)
        except (ValueError, RecursionError) as error:
            raise ValueError("Введите корректный JSON-LD (объект или массив).") from error
    row["basis"] = source(db, pid, report, row, current)
    row["origin"] = origin
    return row


def identity(row):
    return tuple(row[key] for key in ("platform", "target", "field", "subject"))


def _conflict(db, pid, package_id, row, change_id=None):
    return any(identity(other) == identity(row) and other["status"] != "rejected" and other["id"] != change_id
               for other in changes(db, pid, package_id))


def duplicates(db, pid, package_id, report, row):
    others = [other for other in changes(db, pid, package_id)
              if other["id"] != row.get("id") and other["status"] != "rejected"]
    if any(identity(other) == identity(row) for other in others):
        return ["В пакете уже есть правка для этого объекта и поля."]
    field = row["field"]
    value = text_key(row["proposed"])
    if row["platform"] != "website" or field not in {"title", "description", "h1"} or not value:
        return []
    known = {other["target"] for other in others if other["platform"] == "website" and
             other["field"] == field and text_key(other["proposed"]) == value}
    observed_pages = {}
    for page in _observations(db, pid, report):
        target = _url_key(page["final_url"])
        if target and target not in observed_pages:
            observed_pages[target] = {**page, "data": json.loads(page["data"])}
    for page in _own(report)["pages"]:
        observed_pages.setdefault(_url_key(page["final_url"]), page)
    for target, page in observed_pages.items():
        if target in {"", row["target"]}:
            continue
        original = _page_value(page, field, "")
        variants = original if isinstance(original, list) else [original]
        if any(isinstance(item, str) and text_key(item) == value for item in variants):
            known.add(target)
    return [f"Совпадение {inputs.WEBSITE[field]}: {target}" for target in sorted(known)]


def _write_history(db, change_id, event):
    db.execute("""INSERT INTO optimizer_history(change_id,revision,event,payload,status)
                  SELECT id,revision,?,payload,status FROM optimizer_changes WHERE id=?""", (event, change_id))


def _add(db, package_id, row):
    ident = db.execute("INSERT INTO optimizer_changes(package_id,payload,status) VALUES(?,?,'draft')",
                       (package_id, inputs.json_text(row))).lastrowid
    _write_history(db, ident, "create")
    return ident


def add(db, pid, package_id, payload):
    with atomic(db):
        row = validate(db, pid, audit(db, pid, package_id), payload, "manual")
        if _conflict(db, pid, package_id, row):
            raise ValueError("Правка для этого объекта и поля уже есть.")
        return _add(db, package_id, row)


def _replace(db, old, row, status, event):
    db.execute("UPDATE optimizer_changes SET payload=?,status=?,revision=revision+1 WHERE id=?",
               (inputs.json_text(row), status, old["id"]))
    _write_history(db, old["id"], event)


def _payload(row):
    return {key: row[key] for key in FIELDS | {"basis", "origin"}}


def _version(row, revision):
    if row["revision"] != revision:
        raise ValueError("Изменение было обновлено. Перезагрузите карточку.")


def edit(db, pid, package_id, change_id, revision, payload, refresh=False):
    with atomic(db):
        old = change(db, pid, package_id, change_id)
        _version(old, revision)
        if old["status"] in {"implemented", "verified"}:
            raise ValueError("Сначала отмените локальную отметку о внедрении или проверке.")
        row = validate(db, pid, audit(db, pid, package_id), payload, old["origin"], current=refresh)
        if _conflict(db, pid, package_id, row, change_id):
            raise ValueError("Правка для этого объекта и поля уже есть.")
        if identity(row) == identity(old) and not refresh:
            row["basis"] = old["basis"]
        _replace(db, old, row, "draft", "refresh" if refresh else "edit")


def status(db, pid, package_id, change_id, revision, target):
    with atomic(db):
        old = change(db, pid, package_id, change_id)
        _version(old, revision)
        if target not in NEXT[old["status"]]:
            raise ValueError("Переход в этот статус недоступен.")
        report = audit(db, pid, package_id)
        if target == "approved" and stale(db, pid, report, old):
            raise ValueError("Исходные данные изменились. Обновите основание и проверьте черновик.")
        if target != "rejected" and _conflict(db, pid, package_id, old, change_id):
            raise ValueError("Правка для этого объекта и поля уже есть.")
        _replace(db, old, _payload(old), target, "status")


def undo(db, pid, package_id, change_id, revision):
    with atomic(db):
        entries = history(db, pid, package_id, change_id)
        latest = entries[0]
        _version(latest, revision)
        # Undo moves backward across prior actions and appends a new history row.
        stack = []
        for entry in reversed(entries):
            if entry["event"] == "undo":
                stack.pop()
            else:
                stack.append(entry)
        if len(stack) < 2:
            raise ValueError("Предыдущей версии нет. Черновик можно отклонить.")
        previous = stack[-2]
        if previous["status"] != "rejected" and _conflict(db, pid, package_id, previous, change_id):
            raise ValueError("Правка для этого объекта и поля уже есть.")
        _replace(db, {"id": change_id}, _payload(previous), previous["status"], "undo")


def photos(db, pid, package_id):
    package(db, pid, package_id)
    return [dict(row) for row in db.execute(
        "SELECT * FROM optimizer_media WHERE project_id=? AND package_id=? ORDER BY result_id,platform,target,service",
        (pid, package_id))]


def attach(db, pid, package_id, result_id, platform, target, service):
    report = audit(db, pid, package_id)
    if platform not in inputs.PLATFORMS:
        raise ValueError("Неизвестная площадка.")
    target = normalize_url(inputs.checked_text(target, 4000, True))
    if platform == "website" and engine.host(target) != engine.host(_own(report)["scan"]["site_url"]):
        raise ValueError("Выберите страницу собственного сайта.")
    if platform != "website" and target != _url_key(inputs.settings(db, pid, platform).get("url", "")):
        raise ValueError("Выберите URL карточки из профиля площадки.")
    service = inputs.checked_text(service, 250)
    if not any(row["id"] == result_id for row in media.history(db, pid)):
        raise ValueError("Результат не найден в проекте.")
    with atomic(db):
        db.execute("INSERT INTO optimizer_media VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                   (pid, package_id, result_id, platform, target, service))


def detach(db, pid, package_id, row):
    package(db, pid, package_id)
    with atomic(db):
        db.execute("""DELETE FROM optimizer_media WHERE project_id=? AND package_id=? AND result_id=?
                      AND platform=? AND target=? AND service=?""",
                   (pid, package_id, *(row[key] for key in ("result_id", "platform", "target", "service"))))
