import json

import streamlit as st

from coce_echo.discovery.profiles import get_profile
from coce_echo.semantic import storage as semantic
from coce_echo.ui_details import show as show_details
from . import engine, exchange, library


def _options(rows):
    return {r["id"]:f'{r["original_name"]} · {r["id"][:8]}' for r in rows}


def _notify(message):
    st.session_state.media_notice = message
    st.rerun()


def _library(db,pid):
    with st.form(f"media_upload_{pid}",clear_on_submit=True):
        files = st.file_uploader("Фотографии JPEG, PNG или WebP", type=["jpg","jpeg","png","webp"],
                                 accept_multiple_files=True, max_upload_size=40)
        if st.form_submit_button("Добавить в библиотеку"):
            added = duplicates = 0
            errors = []
            for file in files:
                try:
                    _, created = library.add(db,pid,file.name,file.getvalue())
                    added += int(created)
                    duplicates += int(not created)
                except ValueError as error:
                    errors.append(f"{file.name} — {error}")
            st.info(f"Добавлено: {added}. Дубликатов: {duplicates}.")
            for error in errors:
                st.error(error)
    rows = library.assets(db,pid)
    if not rows:
        st.info("Загрузите фотографии для этого проекта.")
        return
    query = st.text_input("Поиск по имени или описанию").strip().casefold()
    categories = st.multiselect("Категории",sorted({r["details"]["category"] for r in rows if r["details"]["category"]}))
    rows = [r for r in rows if (not categories or r["details"]["category"] in categories)
            and query in " ".join([r["original_name"],r["details"]["filename"],r["details"]["description"]]).casefold()]
    if not rows:
        st.info("Фотографий по этим условиям нет.")
        return
    labels = _options(rows)
    ident = st.selectbox("Фотография",list(labels),format_func=labels.get,key=f"media_asset_{pid}")
    row = next(r for r in rows if r["id"]==ident)
    st.image(library.thumbnail(db,pid,ident),caption=f'{row["format"]} · {row["width"]} × {row["height"]} · {row["size"]} байт')
    if st.button("Прочитать метаданные оригинала",disabled=not engine.executable()):
        show_details(engine.inspect_metadata(library.original(db,pid,ident),row["format"]))
    _edit(db,pid,row)


def _edit(db,pid,row):
    ident, d = row["id"],row["details"]
    profile = get_profile(db,pid)
    keys = {k["id"]:k["phrase"] for k in semantic.keywords(db,pid) if k["status"]!="excluded" or k["id"] in d["keyword_ids"]}
    clusters = {0:"Без кластера",**{c["id"]:c["name"] for c in semantic.clusters(db,pid)}}
    missing = library.missing_alt(db,pid)
    refs = {"":"Без привязки",**{key:f'{item["url"]} · {item["evidence"]} · {item["page"]}' +
            (f' · аудит №{item["audits"][0]}' if item["audits"] else "") for key,item in missing.items()}}
    with st.form(f"media_edit_{pid}_{ident}"):
        description = st.text_area("Описание содержимого",d["description"])
        selected = st.multiselect("Релевантные ключи Semantic",list(keys),format_func=keys.get,
                                  default=[i for i in d["keyword_ids"] if i in keys])
        values = {"description":description,"keyword_ids":selected}
        for field,label in [("filename","Имя файла без расширения"),("category","Категория"),("title","Title"),
                            ("creator","Creator"),("copyright","Copyright"),("alt","ALT"),("caption","Подпись")]:
            values[field] = st.text_input(label,d[field])
        values["keywords"] = [k.strip() for k in st.text_area("Keywords, по одному в строке","\n".join(d["keywords"])).splitlines() if k.strip()]
        services = list(dict.fromkeys(["",*profile["services"],d["service"]]))
        values["service"] = st.selectbox("Услуга",services,index=services.index(d["service"]),format_func=lambda s:s or "Без услуги")
        values["cluster_id"] = st.selectbox("Кластер",list(clusters),index=list(clusters).index(
            d["cluster_id"] if d["cluster_id"] in clusters else 0),format_func=clusters.get) or None
        values["target_url"] = st.text_input("Целевая страница",d["target_url"])
        values["missing_alt_ref"] = st.selectbox("Изображение без ALT из Crawler или Intelligence",list(refs),
            index=list(refs).index(d["missing_alt_ref"]) if d["missing_alt_ref"] in refs else 0,format_func=refs.get)
        save = st.form_submit_button("Сохранить карточку")
        generate = st.form_submit_button("Заполнить имя, Keywords, ALT и подпись из описания")
    if save or generate:
        if generate:
            values.update(filename=engine.suggest(description,profile["organization_name"],profile["city"],
                                                  [keys[k] for k in selected],"photo-"+ident[:12]),
                          alt=description.strip(),caption=description.strip(),
                          keywords=list(dict.fromkeys([*values["keywords"],*(keys[k] for k in selected)])))
        library.update(db,pid,ident,values)
        _notify("Карточка сохранена.")


def _processing(db,pid):
    profiles = library.profiles(db,pid)
    name = st.selectbox("Профиль",list(profiles),key=f"media_profile_{pid}")
    st.caption("Это редактируемые настройки экспорта. Для JPEG прозрачные области заполняются белым.")
    current = profiles[name]
    with st.form(f"profile_settings_{pid}_{name}"):
        fmt = st.selectbox("Формат",list(engine.EXT),index=list(engine.EXT).index(current["format"]))
        a,b = st.columns(2)
        width = a.number_input("Макс. ширина",1,12000,current["width"])
        height = b.number_input("Макс. высота",1,12000,current["height"])
        quality = st.slider("Качество JPEG/WebP или степень сжатия PNG",1,100,current["quality"])
        if st.form_submit_button("Сохранить профиль"):
            library.save_profile(db,pid,name,dict(format=fmt,width=width,height=height,quality=quality))
            _notify("Профиль сохранён.")
    labels = _options(library.assets(db,pid))
    ids = st.multiselect("Фотографии для обработки",list(labels),format_func=labels.get,key=f"batch_{pid}")
    if st.button("Обработать выбранные фотографии",disabled=not ids or not engine.executable()):
        successes = 0
        for ident in ids:
            try:
                library.process(db,pid,ident,name,current)
                successes += 1
            except (ValueError,OSError) as error:
                st.error(f"{labels[ident]} — {error}")
        st.info(f"Сохранено результатов: {successes} из {len(ids)}.")


def _history(db,pid):
    rows = library.history(db,pid)
    if not rows:
        st.info("Обработанных фотографий пока нет.")
        return
    labels = {r["id"]:f'№{r["id"]} · {r["filename"]} · {r["created_at"]} UTC' for r in rows}
    ident = st.selectbox("Результат",list(labels),format_func=labels.get,key=f"media_result_{pid}")
    r = next(r for r in rows if r["id"]==ident)
    m = r["manifest"]
    a,b = st.columns(2)
    a.image(library.thumbnail(db,pid,r["asset_id"]),caption=f'Оригинал · {m["original_width"]} × {m["original_height"]} · {m["original_bytes"]} байт')
    output = library.result_bytes(db,pid,ident)
    b.image(output,caption=f'Результат · {m["width"]} × {m["height"]} · {r["size"]} байт')
    st.text(f'Экономия: {m["saved_bytes"]} байт ({100*m["saved_bytes"]/m["original_bytes"]:.1f} %)')
    show_details(m["verified_metadata"])
    st.download_button("Скачать изображение",output,file_name=r["filename"],mime="image/"+m["settings"]["format"].lower())
    ids = st.multiselect("Результаты для экспорта",list(labels),format_func=labels.get,key=f"media_export_{pid}")
    if ids:
        db_path = _path(db)
        manifest,csv_data = exchange.manifests([row for row in rows if row["id"] in ids])
        st.download_button("Скачать ZIP с манифестами",lambda: _zip_results(pid,ids,db_path),file_name="media.zip")
        st.download_button("Манифест JSON",manifest,file_name="manifest.json")
        st.download_button("Манифест CSV",csv_data,file_name="manifest.csv")


def _path(db):
    from pathlib import Path
    return Path(db.execute("PRAGMA database_list").fetchone()["file"])


def _zip_results(pid,ids,path):
    from coce_echo.database import open_database
    with open_database(path) as db:
        return exchange.result_zip(db,pid,ids)


def _chat(db,pid):
    catalog = exchange.catalog(db,pid)
    st.download_button("Каталог и контекст JSON",json.dumps(catalog,ensure_ascii=False,indent=2),file_name="image-catalog.json")
    st.download_button("Задание для ChatGPT",exchange.PROMPT,file_name="image-task.txt")
    labels = _options(catalog["images"])
    ids = st.multiselect("Фотографии для внешнего анализа",list(labels),format_func=labels.get,key=f"visual_{pid}")
    if ids and st.button("Подготовить фотографии без исходных метаданных"):
        st.download_button("Скачать фотографии для анализа",exchange.visual_zip(db,pid,ids),file_name="visual.zip",
                           on_click="ignore")
    upload = st.file_uploader("Предложения ChatGPT",type=["json"],key=f"media_json_{pid}",max_upload_size=2)
    text = st.text_area("Или вставьте JSON",key=f"media_text_{pid}")
    raw = upload.getvalue().decode("utf-8-sig") if upload else text
    if raw:
        proposals = exchange.preview(db,pid,raw)
        st.subheader("Предварительный просмотр")
        fields = {"filename": "Имя файла", "description": "Описание", "alt": "ALT",
                  "keywords": "Ключевые слова"}
        st.dataframe([{"Фотография": labels.get(ident, ident), "Поле": fields.get(field, field),
                       "Предложение": "; ".join(map(str, value)) if isinstance(value, list) else value}
                      for ident, patch in proposals.items() for field, value in patch.items()], hide_index=True)
        if st.button("Подтвердить и применить предложения"):
            count = exchange.apply(db,pid,raw)
            st.success(f"Обновлено карточек: {count}.")


def render_media(db,pid):
    st.title("Media")
    if not engine.executable():
        st.warning(engine.EXIF_HELP)
    if notice := st.session_state.pop("media_notice",None):
        st.success(notice)
    pages = {"Библиотека":_library,"Обработка":_processing,"История и экспорт":_history,"Обмен с ChatGPT":_chat}
    section = st.radio("Image Engine", list(pages), horizontal=True, label_visibility="collapsed",
                       key=f"media_section_{pid}")
    try:
        pages[section](db,pid)
    except (OSError,ValueError) as error:
        st.error(str(error))
