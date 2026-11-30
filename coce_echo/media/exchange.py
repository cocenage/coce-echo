import csv
import json
from io import BytesIO, StringIO
from zipfile import ZIP_STORED, ZipFile

from coce_echo.discovery.profiles import get_profile
from coce_echo.discovery.registry import atomic
from coce_echo.semantic import storage as semantic

from . import engine, library


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def catalog(db,pid):
    return {"schema_version":"0.6", "project":get_profile(db,pid),
            "keywords":[{"id":r["id"], "phrase":r["phrase"]} for r in semantic.keywords(db,pid) if r["status"]!="excluded"],
            "clusters":semantic.clusters(db,pid),
            "images":[{**row,"visual_file":row["id"]+".jpg"} for row in library.assets(db,pid)]}


PROMPT = """Открой приложенные фотографии и сопоставь их с каталогом по идентификаторам файлов.
Для каждой фактически просмотренной фотографии предложи читаемое имя без расширения, описание,
ALT и только относящиеся к содержимому ключи. Используй профиль как контекст. Не придумывай место,
даты, авторство или невидимые детали. Пропусти фото, которое не удалось посмотреть.
Верни только JSON с полями schema_version ("0.6") и images (массив). Каждая запись содержит id
из каталога и одно или несколько полей filename, description, alt, keywords (массив строк).
В filename допустимы буквы, цифры, пробелы, дефис и подчёркивание."""


def visual_zip(db,pid,ids):
    output = BytesIO()
    with ZipFile(output,"w",ZIP_STORED) as archive:
        for ident in dict.fromkeys(ids):
            raw = library.original(db,pid,ident)
            preview = engine.render(raw, {"format":"JPEG","width":1600,"height":1600,"quality":88})
            archive.writestr(ident+".jpg",preview)
    return output.getvalue()


def preview(db,pid,raw):
    if len(raw.encode("utf-8")) > 2*1024*1024:
        raise ValueError("Максимальный размер JSON — 2 МиБ.")
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError("Некорректный JSON.") from error
    if (not isinstance(doc,dict) or set(doc)!={"schema_version","images"} or doc["schema_version"]!="0.6"
            or not isinstance(doc["images"],list) or not 1 <= len(doc["images"]) <= 500):
        raise ValueError("Ожидается JSON версии 0.6 с массивом images от 1 до 500 строк.")
    result = {}
    for row in doc["images"]:
        if (not isinstance(row,dict) or not isinstance(row.get("id"),str) or len(row)<2
                or set(row)-{"id","filename","description","alt","keywords"} or row["id"] in result):
            raise ValueError("Проверьте идентификаторы и поля рекомендаций.")
        patch = {key:value for key,value in row.items() if key!="id"}
        library.validate(db,pid,row["id"],patch)
        result[row["id"]] = patch
    return result


def apply(db,pid,raw):
    with atomic(db):
        changes = preview(db,pid,raw)
        for ident,patch in changes.items():
            library.update(db,pid,ident,patch)
    return len(changes)


def manifests(rows):
    docs = [{**r["manifest"], "result_id":r["id"], "created_at":r["created_at"],
             "archive_path":f'{r["id"]}/{r["filename"]}'} for r in rows]
    file = StringIO()
    fields = ["result_id","asset_id","archive_path","filename","alt","caption","description","target_url","keywords",
              "profile","original_bytes","output_bytes","saved_bytes"]
    writer = csv.DictWriter(file, fieldnames=fields)
    writer.writeheader()
    for item in docs:
        line = {key:item[key] for key in fields}
        line["keywords"] = _json(line["keywords"])
        for key,value in line.items():
            if isinstance(value,str) and value.lstrip().startswith(("=", "+", "-", "@")):
                line[key] = "'" + value
        writer.writerow(line)
    return _json({"schema_version":"0.6","results":docs}),file.getvalue().encode("utf-8-sig")


def result_zip(db,pid,ids):
    selected = set(ids)
    rows = [row for row in library.history(db,pid) if row["id"] in selected]
    if len(rows)!=len(selected):
        raise ValueError("Результат не найден в проекте.")
    manifest, csv_bytes = manifests(rows)
    output = BytesIO()
    with ZipFile(output,"w",ZIP_STORED) as archive:
        for row in rows:
            archive.writestr(f'{row["id"]}/{row["filename"]}',library.result_bytes(db,pid,row["id"]))
        archive.writestr("manifest.json",manifest)
        archive.writestr("manifest.csv",csv_bytes)
    return output.getvalue()
