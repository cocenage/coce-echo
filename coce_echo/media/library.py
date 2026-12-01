"""Project-scoped immutable originals and export snapshots."""
import hashlib
import json
from io import BytesIO
from pathlib import PureWindowsPath
from uuid import uuid4
from coce_echo.discovery.registry import atomic

SCHEMA = (
    """CREATE TABLE media_assets (
        id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        original_name TEXT NOT NULL, sha256 TEXT NOT NULL, format TEXT NOT NULL,
        width INTEGER NOT NULL, height INTEGER NOT NULL, size INTEGER NOT NULL,
        original BLOB NOT NULL, thumb BLOB NOT NULL, details TEXT NOT NULL,
        UNIQUE(project_id, sha256), UNIQUE(project_id,id)
    )""",
    """CREATE TABLE media_profiles (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL, settings TEXT NOT NULL, PRIMARY KEY(project_id,name)
    )""",
    """CREATE TABLE media_results (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, asset_id TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, size INTEGER NOT NULL,
        filename TEXT NOT NULL, manifest TEXT NOT NULL, output BLOB NOT NULL,
        FOREIGN KEY(project_id,asset_id) REFERENCES media_assets(project_id,id) ON DELETE CASCADE
    )""",
    "CREATE INDEX media_results_project ON media_results(project_id,id)",
)

DEFAULTS = {
    "Website": ("WEBP",1600,1600,82), "Яндекс Карты": ("JPEG",1920,1920,88),
    "2ГИС": ("JPEG",1600,1600,88), "Social Media": ("JPEG",1440,1440,85),
    "Custom": ("PNG",2048,2048,75),
}
TEXT_FIELDS = ("filename","category","title","description","creator","copyright","alt","caption",
               "service","target_url","missing_alt_ref")
ASSET_COLUMNS = "id, original_name, sha256, format, width, height, size, details"


def _unpack(row):
    return {**row, "details": json.loads(row["details"])}


def assets(db, pid):
    return [_unpack(row) for row in db.execute(
        f"SELECT {ASSET_COLUMNS} FROM media_assets WHERE project_id=? ORDER BY rowid", (pid,))]


def asset(db, pid, ident):
    row = db.execute(f"SELECT {ASSET_COLUMNS} FROM media_assets WHERE project_id=? AND id=?", (pid, ident)).fetchone()
    if row is None:
        raise ValueError("Изображение не найдено в проекте.")
    return _unpack(row)


def add(db, pid, name, raw):
    from .engine import identify

    digest = hashlib.sha256(raw).hexdigest()
    existing = db.execute("SELECT id FROM media_assets WHERE project_id=? AND sha256=?", (pid,digest)).fetchone()
    if existing:
        return existing[0], False
    fmt, width, height, thumb = identify(raw)
    ident = uuid4().hex
    details = dict.fromkeys(TEXT_FIELDS, "")
    details.update(filename="photo-"+ident[:12], keywords=[], keyword_ids=[], cluster_id=None)
    with db:
        cursor = db.execute(
            """INSERT INTO media_assets(id, project_id, original_name, sha256, format, width, height, size,
               original,thumb,details) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(project_id,sha256) DO NOTHING""",
            (ident,pid,PureWindowsPath(name).name[:250],digest,fmt,width,height,len(raw),raw,thumb,json.dumps(details)))
        if not cursor.rowcount:
            return db.execute("SELECT id FROM media_assets WHERE project_id=? AND sha256=?", (pid,digest)).fetchone()[0], False
    return ident, True


def _blob(db, pid, ident, table, column):
    row = db.execute(f"SELECT {column} FROM {table} WHERE project_id=? AND id=?", (pid,ident)).fetchone()
    if row is None:
        raise ValueError("Файл не найден в проекте.")
    return row[0]


def original(db, pid, ident):
    return _blob(db, pid, ident, "media_assets", "original")


def thumbnail(db, pid, ident):
    return _blob(db, pid, ident, "media_assets", "thumb")


def result_bytes(db, pid, ident):
    return _blob(db, pid, ident, "media_results", "output")


def missing_alt(db, pid):
    """Stable references to observed page images, including Intelligence audit evidence."""
    found = {}
    pages = db.execute("""SELECT scan_id, id, final_url, json_extract(data,'$.images') AS images
                          FROM crawl_pages WHERE project_id=? ORDER BY id""", (pid,))
    for row in pages:
        ref = f'scan:{row["scan_id"]}/page:{row["id"]}'
        for img in json.loads(row["images"] or "[]"):
            if isinstance(img, dict) and "alt" in img and img["alt"] is None and img.get("url"):
                found[ref+" "+img["url"]] = {"page":row["final_url"], "url":img["url"], "evidence":ref, "audits":[]}
    audits = db.execute("""SELECT id, json_extract(report,'$.findings') AS findings
                           FROM intelligence_audits WHERE project_id=? ORDER BY id DESC""", (pid,))
    for audit in audits:
        for finding in json.loads(audit["findings"] or "[]"):
            if finding["rule"] == "missing_alt":
                for url in finding["observed"]:
                    ref = finding["evidence"][0]
                    item = found.setdefault(ref+" "+url, {"page":finding["target_url"], "url":url, "evidence":ref, "audits":[]})
                    if audit["id"] not in item["audits"]:
                        item["audits"].append(audit["id"])
    return found


def validate(db, pid, ident, patch):
    from coce_echo.crawler.transport import checked_url
    from .engine import filename

    data = asset(db,pid,ident)["details"] | patch
    if set(patch) - {*TEXT_FIELDS, "keywords", "keyword_ids", "cluster_id"}:
        raise ValueError("Неизвестное поле изображения.")
    if any(not isinstance(data[k],str) or len(data[k]) > 4000 or "\0" in data[k] for k in TEXT_FIELDS):
        raise ValueError("Текстовое поле должно содержать до 4000 символов.")
    filename(data["filename"])
    if data["target_url"]:
        checked_url(data["target_url"])
    keywords = data["keywords"]
    if (not isinstance(keywords,list) or len(keywords)>100 or
            any(not isinstance(k,str) or not k.strip() or len(k)>250 or "\0" in k for k in keywords)):
        raise ValueError("Проверьте список ключевых слов.")
    ids = data["keyword_ids"]
    if not isinstance(ids,list) or any(type(i) is not int for i in ids):
        raise ValueError("Проверьте привязку ключей Semantic.")
    for i in ids:
        if not db.execute("SELECT 1 FROM semantic_keywords WHERE project_id=? AND id=?", (pid,i)).fetchone():
            raise ValueError("Ключ Semantic не найден.")
    cluster = data["cluster_id"]
    if cluster is not None and (type(cluster) is not int or not db.execute(
            "SELECT 1 FROM semantic_clusters WHERE project_id=? AND id=?", (pid,cluster)).fetchone()):
        raise ValueError("Кластер не найден.")
    if patch.get("missing_alt_ref") and patch["missing_alt_ref"] not in missing_alt(db,pid):
        raise ValueError("Снимок изображения не найден.")
    data["keywords"] = list(dict.fromkeys(k.strip() for k in keywords))
    return data


def update(db, pid, ident, patch):
    from coce_echo.discovery.registry import atomic
    with atomic(db):
        data = validate(db,pid,ident,patch)
        db.execute("UPDATE media_assets SET details=? WHERE project_id=? AND id=?", (json.dumps(data),pid,ident))


def profiles(db, pid):
    items = {name: dict(zip(("format","width","height","quality"), values, strict=True)) for name,values in DEFAULTS.items()}
    items.update({row["name"]:json.loads(row["settings"]) for row in db.execute(
        "SELECT name,settings FROM media_profiles WHERE project_id=?", (pid,))})
    return items


def save_profile(db, pid, name, settings):
    from .engine import options
    options(settings)
    if name not in DEFAULTS:
        raise ValueError("Неизвестный профиль.")
    with db:
        db.execute("""INSERT INTO media_profiles VALUES(?,?,?) ON CONFLICT(project_id,name)
                      DO UPDATE SET settings=excluded.settings""", (pid,name,json.dumps(settings)))


def process(db, pid, ident, profile, settings):
    from PIL import Image
    from .engine import EXT, process_image
    a = asset(db,pid,ident)
    details = a["details"]
    converted, verified = process_image(original(db,pid,ident),settings,details)
    name = details["filename"] + "." + EXT[settings["format"]]
    with Image.open(BytesIO(converted)) as result:
        width, height = result.size
    manifest = {**details, "asset_id":ident, "filename":name, "original_name":a["original_name"],
                "original_width":a["width"], "original_height":a["height"], "width":width, "height":height,
                "original_sha256":a["sha256"], "original_bytes":a["size"], "output_bytes":len(converted),
                "saved_bytes":a["size"]-len(converted), "profile":profile, "settings":settings,
                "verified_metadata":verified}
    with atomic(db):
        return db.execute("""INSERT INTO media_results(project_id,asset_id,size,filename,manifest,output)
                             VALUES(?,?,?,?,?,?)""", (pid,ident,len(converted),name,json.dumps(manifest),converted)).lastrowid


def history(db, pid):
    return [{**row,"manifest":json.loads(row["manifest"])} for row in db.execute(
        "SELECT id,asset_id,created_at,size,filename,manifest FROM media_results WHERE project_id=? ORDER BY id DESC", (pid,))]
