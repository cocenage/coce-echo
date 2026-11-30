import hashlib
import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from PIL import Image, ImageCms

from coce_echo.database import open_database
from coce_echo.projects import create_project
from coce_echo.media import engine, library, exchange


def photo(fmt="PNG", color=(20, 30, 40, 80)):
    output = BytesIO()
    Image.new("RGBA", (40, 20), color).save(output, fmt)
    return output.getvalue()


def test_library_isolation_and_originals(tmp_path):
    with open_database(tmp_path / "db") as db:
        raw = photo()
        first, created = library.add(db, 1, "../Фото.png", raw)
        assert created
        assert library.add(db, 1, "second.png", raw) == (first, False)
        other = create_project(db, "Зал", "Омск")
        second, created = library.add(db, other, "a", raw)
        assert created and first != second
        with pytest.raises(ValueError):
            library.original(db, other, first)
        with pytest.raises(ValueError):
            library.add(db, 1, "broken.jpg", b"truncated")
        row, = library.assets(db, 1)
        assert row["sha256"] == hashlib.sha256(raw).hexdigest()
        assert library.original(db, 1, first) == raw
        assert Image.open(BytesIO(library.thumbnail(db, 1, first))).size == (40,20)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_write_verified_metadata_and_strip_gps(tmp_path, fmt):
    if not engine.executable():
        pytest.skip("Install ExifTool for metadata integration tests")
    with open_database(tmp_path / "db") as db:
        image = Image.new("RGB", (40,20), "red")
        exif = Image.Exif()
        exif[274] = 6
        exif[34853] = {1:"N",2:(51.0,0.0,0.0),3:"E",4:(71.0,0.0,0.0)}
        exif[36867] = "2011:01:02 01:02:03"
        out = BytesIO()
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        image.save(out, "JPEG", exif=exif, icc_profile=icc)
        raw = out.getvalue()
        asset, _ = library.add(db,1,"../original.jpg",raw)
        assert any("GPSLatitude" in tag for tag in engine.inspect_metadata(raw, "JPEG"))
        library.update(db,1,asset,{"filename":"спортзал", "description":"Красный фон","title":"Фон",
                                  "creator":"Автор","copyright":"Права","alt":"Фон","caption":"Подпись",
                                  "keywords":["красный","фон"]})
        result = library.process(db,1,asset,"Website",dict(format=fmt,width=10,height=16,quality=82))
        data = library.result_bytes(db,1,result)
        with Image.open(BytesIO(data)) as converted:
            assert converted.size == (8,16) and converted.format == fmt
            assert converted.info["icc_profile"]
        tags = engine.inspect_metadata(data,fmt)
        assert not any("GPS" in key or "DateTimeOriginal" in key for key in tags)
        assert tags["XMP-dc:Description"] == "Красный фон"
        assert tags["XMP-dc:Subject"] == ["красный","фон"]
        assert library.original(db,1,asset) == raw
        entry, = library.history(db,1)
        assert entry["size"] == len(data) and entry["manifest"]["alt"] == "Фон"


def test_safe_names_and_transparency():
    for unsafe in ("../hello", r"a\b", "CON", "NUL.txt", "a:stream", "/temp", "a."):
        with pytest.raises(ValueError):
            engine.filename(unsafe)
    data = engine.render(photo(),dict(format="PNG",width=10,height=10,quality=80))
    assert Image.open(BytesIO(data)).convert("RGBA").getpixel((0,0))[3] == 80


def test_upgrade_from_05_preserves_audit(tmp_path):
    import sqlite3
    from contextlib import closing
    from coce_echo.migrations import MIGRATIONS
    from coce_echo.intelligence import store

    path = tmp_path / "existing.sqlite3"
    with closing(sqlite3.connect(path)) as old, old:
        for migration in MIGRATIONS[:5]:
            for sql in migration:
                old.execute(sql)
        old.execute("PRAGMA user_version=5")
        old.execute("""INSERT INTO intelligence_audits(project_id,site_url,token,report)
                       VALUES(1,'https://example.org/','saved','{"findings":[]}')""")
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] >= 6
        assert store.load(db,1,1)["audit_token"] == "saved"
        assert library.assets(db,1) == [] and library.history(db,1) == []
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_external_review_and_project_boundaries(tmp_path):
    with open_database(tmp_path / "db") as db:
        ident, _ = library.add(db,1,"фото.png",photo())
        other = create_project(db,"Второй","Омск")
        foreign, _ = library.add(db,other,"фото.png",photo())
        catalog = exchange.catalog(db,1)
        assert [i["id"] for i in catalog["images"]] == [ident]
        assert catalog["project"]["city"] == "Пыть-Ях"
        with ZipFile(BytesIO(exchange.visual_zip(db,1,[ident]))) as archive:
            assert archive.namelist() == [ident+".jpg"]
            assert Image.open(BytesIO(archive.read(ident+".jpg"))).format == "JPEG"
        with pytest.raises(ValueError):
            exchange.visual_zip(db,1,[foreign])
        patch = {"id":ident, "alt":"Цветной фон","keywords":["фон"],"filename":"цветной-фон"}
        def document(*images):
            return json.dumps({"schema_version":"0.6","images":images})
        assert exchange.preview(db,1,document(patch))[ident]["alt"] == patch["alt"]
        for invalid in ({"id":foreign,"alt":"Чужое"}, patch, {"id":ident,"extra":1}):
            with pytest.raises(ValueError):
                exchange.apply(db,1,document(patch,invalid))
        with pytest.raises(ValueError):
            exchange.apply(db,1,document({**patch,"filename":"../photo"}))
        assert library.asset(db,1,ident)["details"]["alt"] == ""
        assert exchange.apply(db,1,document(patch)) == 1
        assert library.asset(db,1,ident)["details"]["alt"] == patch["alt"]
        assert library.asset(db,other,foreign)["details"]["alt"] == ""


def test_batch_and_manifest_snapshots(tmp_path):
    import csv
    from io import StringIO
    if not engine.executable():
        pytest.skip("Install ExifTool for export integration tests")
    with open_database(tmp_path / "db") as db:
        other = create_project(db,"Второй","Омск")
        options = dict(format="PNG",width=30,height=30,quality=60)
        library.save_profile(db,1,"Custom",options)
        assert library.profiles(db,other)["Custom"] != options
        ids = []
        for i in range(2):
            asset, _ = library.add(db,1,"../foto.png",photo(color=(10,10,i,90)))
            library.update(db,1,asset,{"filename":"фон","alt":"=фон","target_url":"https://example.org/"})
            ids.append(library.process(db,1,asset,"Custom",options))
        library.update(db,1,asset,{"alt":"Вторая версия"})
        ids.append(library.process(db,1,asset,"Custom",options))
        assert library.history(db,other) == []
        with pytest.raises(ValueError):
            exchange.result_zip(db,other,ids)
        with ZipFile(BytesIO(exchange.result_zip(db,1,ids))) as archive:
            assert len(set(archive.namelist())) == 5
            records = json.loads(archive.read("manifest.json"))["results"]
            assert [r["alt"] for r in records] == ["Вторая версия","=фон","=фон"]
            for row in records:
                assert row["archive_path"] == f'{row["result_id"]}/фон.png'
                output = archive.read(row["archive_path"])
                assert output == library.result_bytes(db,1,row["result_id"])
                assert row["saved_bytes"] == row["original_bytes"] - len(output)
                assert row["width"] == 30 and row["height"] == 15
            csv_rows = list(csv.DictReader(StringIO(archive.read("manifest.csv").decode("utf-8-sig"))))
            assert csv_rows[-1]["alt"] == "'=фон"


def test_missing_exiftool_diagnostic(tmp_path,monkeypatch):
    monkeypatch.setenv("COCE_ECHO_EXIFTOOL",str(tmp_path / "missing.exe"))
    with open_database(tmp_path / "db") as db:
        ident, _ = library.add(db,1,"test.png",photo())
        with pytest.raises(ValueError,match="COCE_ECHO_EXIFTOOL"):
            library.process(db,1,ident,"Website",library.profiles(db,1)["Website"])
        assert not library.history(db,1)


def test_link_crawler_audit_and_semantic_context(tmp_path):
    from coce_echo.crawler import storage as crawl
    from coce_echo.intelligence import store
    from coce_echo.semantic import storage as semantic

    site = "https://example.org/"
    with open_database(tmp_path / "db") as db:
        other = create_project(db, "Второй", "Омск")
        scan = crawl.create_scan(db,1,site,crawl.ScanSettings())
        crawl.save_page(db,1,scan,dict(url=site, final_url=site, page_key=site, depth=0,
                        status_code=200, response_bytes=24, elapsed_ms=10, error="",
                        data={"title":"Зал", "images":[{"url":site+"one.jpg","alt":None},
                                                     {"url":site+"decorative.png","alt":""}]}))
        crawl.finish_scan(db,1,scan,"completed",[])
        audit = store.create(db,1,scan,[])
        refs = library.missing_alt(db,1)
        ref, = refs
        assert refs[ref]["audits"] == [audit]
        assert refs[ref]["url"] == site+"one.jpg"
        assert library.missing_alt(db,other) == {}
        semantic.add_keywords(db,1,[{"phrase":"Зал"}],"manual")
        keyword, = semantic.keywords(db,1)
        cluster = semantic.save_cluster(db,1,"Залы")
        chosen = {"missing_alt_ref":ref,"keyword_ids":[keyword["id"]],"cluster_id":cluster,
                  "service":"Тренировки","target_url":site}
        ident, _ = library.add(db,1,"file.png",photo())
        foreign, _ = library.add(db,other,"file.png",photo())
        library.update(db,1,ident,chosen)
        for key in ("missing_alt_ref","keyword_ids","cluster_id"):
            with pytest.raises(ValueError):
                library.update(db,other,foreign,{key:chosen[key]})
        assert exchange.catalog(db,1)["images"][0]["details"]["keyword_ids"] == [keyword["id"]]
