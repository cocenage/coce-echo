"""Deterministic rules over frozen project data. No network requests."""
import re
from collections import defaultdict
from urllib.parse import urldefrag, urlsplit

from coce_echo.semantic.analysis import coverage, normalize

SEVERITY = {"problem": "Подтверждённая проблема", "warning": "Предупреждение", "recommendation": "Рекомендация"}
PRIORITY = {"high": "Высокий", "normal": "Обычный", "low": "Низкий"}
COMPLEXITY = {"low": "Низкая", "medium": "Средняя", "high": "Высокая"}
STATUS = {"open": "Открыта", "in_progress": "В работе", "done": "Выполнена", "dismissed": "Отклонена"}
CATEGORIES = {"technical": "Техника", "metadata": "Метаданные", "images": "Изображения", "local": "Локальные сведения",
              "keyword": "Запрос", "service": "Услуга", "cluster": "Кластер", "external": "Внешний анализ"}


def host(url):
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def page_ref(scan, page):
    return f'scan:{scan["id"]}/page:{page["id"]}'


def _html(page):
    return 200 <= (page["status_code"] or 0) < 300 and any(
        field in page["data"] for field in ("title", "description", "headings", "text", "structured_data")
    )


def _search_data(data):
    headings = data.get("headings") or {}
    return {**{field: data.get(field) if isinstance(data.get(field), str) else ""
               for field in ("title", "description", "text")},
            "headings": {field: [v for v in headings[field] if isinstance(v, str)]
                         for field in ("h1", "h2", "h3") if isinstance(headings.get(field), list)}}


def _complete(page):
    data = page["data"]
    return (_html(page) and all(isinstance(data.get(f), str) for f in ("title", "description", "text"))
            and all(isinstance((data.get("headings") or {}).get(f), list) for f in ("h1", "h2", "h3"))
            and "Не удалось извлечь основной текст." not in (data.get("warnings") or []))


def audit_site(scan, pages, local_business=False):
    findings = []

    def add(rule, severity, description, evidence, observed, target):
        findings.append(dict(rule=rule, severity=severity, description=description, evidence=evidence,
                             observed=observed, target_url=target, scan_id=scan["id"]))

    checked = {urldefrag(url).url: p for p in pages for url in (p["url"], p["final_url"]) if p["status_code"]}
    duplicates = defaultdict(list)
    for page in pages:
        url, data, code = page["final_url"], page["data"], page["status_code"]
        ref = page_ref(scan, page)

        def emit(rule, level, message, observed, other=None):
            refs = [ref] if other is None else [ref, page_ref(scan, other)]
            add(rule, level, message, refs, observed, url)

        if code and code >= 400:
            emit("http_error", "problem", f"Страница вернула HTTP {code}", code)
        if not _html(page):
            continue
        directives = [*(data.get("meta_robots") or []), *(data.get("x_robots_tag") or [])]
        noindex = any(re.search(r"\b(noindex|none)\b", value, re.I) for value in directives)
        if noindex:
            emit("noindex", "warning", "Проверить, намеренно ли ограничена индексация", directives)
        for field, label in (("title", "Title"), ("description", "Description"), ("text", "основного текста")):
            value = data.get(field)
            if not isinstance(value, str):
                continue
            norm = normalize(value)
            if not norm and field != "text" and not noindex:
                emit("missing_"+field, "problem" if field == "title" else "recommendation",
                     f"Заполнить {label}", value)
            if norm and (field != "text" or len(norm.split()) >= 20):
                duplicates[field, norm].append(page)
        h1 = (data.get("headings") or {}).get("h1")
        if isinstance(h1, list) and not noindex:
            if not any(heading.strip() for heading in h1):
                emit("missing_h1", "warning", "Проверить основной заголовок страницы", h1)
            elif len(h1) > 1:
                emit("multiple_h1", "warning", "Проверить, относятся ли H1 к самостоятельным разделам",
                     {"h1": h1, "h2": data["headings"].get("h2")})
        canonical = data.get("canonical")
        if canonical == "" and not noindex:
            emit("missing_canonical", "recommendation", "Проверить необходимость canonical", canonical)
        elif canonical:
            dest = checked.get(urldefrag(canonical).url)
            if dest and dest["status_code"] >= 400:
                emit("canonical_http", "problem", "Canonical ведёт на страницу с HTTP-ошибкой", canonical, dest)
            elif host(canonical) != host(url):
                emit("canonical_host", "warning", "Проверить canonical на другом домене", canonical)
            elif dest:
                robots = (dest["data"].get("meta_robots") or []) + (dest["data"].get("x_robots_tag") or [])
                if any(re.search(r"\b(noindex|none)\b", value, re.I) for value in robots):
                    emit("canonical_noindex", "warning", "Цель canonical ограничивает индексацию", robots, dest)
        for link in dict.fromkeys((data.get("internal_links") or [])):
            dest = checked.get(urldefrag(link).url)
            if dest and dest["status_code"] >= 400:
                missing = dest["status_code"] in (404, 410)
                emit("broken_link" if missing else "link_http", "problem" if missing else "warning",
                     "Исправить ссылку на отсутствующую страницу" if missing else "Проверить HTTP-ответ цели ссылки",
                     {"link": link, "status": dest["status_code"]}, dest)
        missing = [img["url"] for img in (data.get("images") or [])
                   if isinstance(img, dict) and img.get("url") and "alt" in img and img["alt"] is None]
        if missing:
            emit("missing_alt", "problem", "У изображений отсутствует атрибут ALT", missing)
        warnings = [w for w in (data.get("warnings") or []) if "разметк" in w or "JSON-LD" in w]
        if warnings:
            emit("schema_parse", "warning", "Проверить исходную структурированную разметку", warnings)
        elif (local_business and urlsplit(url).path in ("", "/") and not noindex
              and isinstance(data.get("structured_data"), dict)
              and all(data["structured_data"].get(k) == [] for k in ("json-ld", "microdata", "rdfa"))):
            emit("local_schema", "recommendation", "Рассмотреть разметку LocalBusiness на главной странице организации",
                 data["structured_data"])

    for (field, _), group in duplicates.items():
        if len(group) > 1:
            refs = [page_ref(scan, p) for p in group]
            add("duplicate_"+field, "warning", f"В снимке повторяется {field}", refs,
                group[0]["data"][field][:500], group[0]["final_url"])

    for note in scan.get("notes", []):
        lower = note.lower()
        if lower.startswith(("ошибка sitemap", "sitemap:")):
            if re.search(r"http 200, найдено адресов: [1-9]", lower):
                continue
            code, label = "sitemap", "Проверить доступность и содержимое Sitemap"
        elif lower.startswith(("robots:", "загрузка запрещена robots.txt:", "robots.txt: http 404", "robots.txt: http 410")):
            code, label = "robots", "Проверить правила доступа и ответ robots.txt"
        else:
            continue
        add(code, "warning", label, [f'scan:{scan["id"]}'], note, scan["site_url"])
    return findings


def evidence_index(inputs):
    refs = {"profile": inputs["profile"]}
    for prefix, collection in (("org", "organizations"), ("source", "sources"), ("key", "keywords"), ("cluster", "clusters")):
        refs.update({f'{prefix}:{r["id"]}': r for r in inputs[collection]})
    for site in inputs["sites"]:
        scan = site["scan"]
        refs[f'scan:{scan["id"]}'] = {**scan, "page_refs": [page_ref(scan, p) for p in site["pages"]]}
        refs.update({page_ref(scan, p): p for p in site["pages"]})
    return refs


def analyze(inputs):
    keys = [k for k in inputs["keywords"] if k["status"] != "excluded"]
    services = [{"id": -i, "phrase": name} for i, name in enumerate(inputs["profile"]["services"], 1)]
    comparisons, findings, opportunities = [], [], []

    def opportunity(category, message, refs, priority, complexity, target="", observation=None):
        opportunities.append(dict(category=category, description=message, evidence=list(dict.fromkeys(refs)),
                                  priority=priority, complexity=complexity, target_url=target, origin="local", status="open",
                                  observation=observation))

    for site in inputs["sites"]:
        scan = site["scan"]
        pages = [p for p in site["pages"] if _html(p)]
        by_url = {p["final_url"]: page_ref(scan, p) for p in pages}
        role = site["role"]
        orgs = [org for org in inputs["organizations"] if host(org["website"]) == host(scan["site_url"])]
        local = bool(orgs or (role == "own" and host(inputs["profile"]["website"]) == host(scan["site_url"])))
        audit = audit_site(scan, site["pages"], local_business=local)
        findings.extend(audit)
        matches = coverage(keys + services, [{**p, "data": _search_data(p["data"])} for p in pages])
        for hits in matches.values():
            for hit in hits:
                hit["evidence"] = by_url[hit["url"]]
        known = bool(pages) and all(_complete(p) for p in pages)
        details = []
        for page in pages:
            data = page["data"]
            schema = data.get("structured_data")
            if any("разметк" in w or "JSON-LD" in w for w in (data.get("warnings") or [])) and not any((schema or {}).values()):
                schema = None
            details.append({"url": page["final_url"], "path": urlsplit(page["final_url"]).path,
                            "depth": page["depth"], "title": data.get("title"), "description": data.get("description"),
                            "h1": (data.get("headings") or {}).get("h1"), "structured_data": schema,
                            "evidence": page_ref(scan, page)})
        topics = []
        for cluster in inputs["clusters"]:
            members = [k for k in keys if k["cluster_id"] == cluster["id"]]
            if members:
                covered = sum(bool(matches[k["id"]]) for k in members)
                topics.append(dict(cluster_id=cluster["id"], name=cluster["name"], total=len(members),
                                   covered=covered if known or covered else None,
                                   keys=[k["id"] for k in members]))
        n_hits = sum(bool(matches[k["id"]]) for k in keys)
        comparisons.append(dict(scan_id=scan["id"], role=role, site_url=scan["site_url"],
                                organization_ids=[org["id"] for org in orgs], html_pages=len(pages),
                                search_fields_complete=known, keywords_covered=n_hits if known or n_hits else None,
                                pages=details, matches={str(k): v for k, v in matches.items()}, clusters=topics,
                                services=[dict(name=s["phrase"], hits=matches[s["id"]]) for s in services]))
        if role == "own":
            for finding in audit:
                rule = finding["rule"]
                category = ("images" if rule == "missing_alt" else "local" if rule == "local_schema"
                            else "metadata" if rule.endswith(("title", "description")) else "technical")
                priority = "high" if finding["severity"] == "problem" and category != "images" else (
                    "low" if finding["severity"] == "recommendation" else "normal")
                opportunity(category, finding["description"], finding["evidence"], priority,
                            "low" if category in {"images", "metadata"} else "medium", finding["target_url"],
                            {"rule": rule, "observed": finding["observed"]})
    own, *rivals = comparisons
    scope = [f'scan:{own["scan_id"]}']
    if own["search_fields_complete"]:
        for key in keys:
            ident = str(key["id"])
            if own["matches"][ident]:
                continue
            rival_hits = [hit["evidence"] for rival in rivals for hit in rival["matches"][ident]]
            priority = "high" if key["status"] == "confirmed" and (rival_hits or key["priority"] == "high") else "normal"
            opportunity("keyword", f'Проверить покрытие фразы «{key["phrase"]}» в собственном снимке',
                        scope + [f'key:{ident}'] + rival_hits, priority, "medium", key["target_url"])
        for i, service in enumerate(own["services"]):
            if not service["hits"]:
                refs = [hit["evidence"] for rival in rivals for hit in rival["services"][i]["hits"]]
                opportunity("service", f'Проверить необходимость страницы услуги «{service["name"]}»',
                            scope + ["profile"] + refs, "normal", "high")
        for cluster in own["clusters"]:
            if cluster["covered"] < cluster["total"]:
                opportunity("cluster", f'Дополнить покрытие «{cluster["name"]}» ({cluster["covered"]} из {cluster["total"]})',
                            scope + [f'cluster:{cluster["cluster_id"]}'] + [f'key:{k}' for k in cluster["keys"]],
                            "normal", "medium")
    for field, label in (("yandex_maps", "Яндекс Карт"), ("doublegis", "2ГИС")):
        if not inputs["profile"].get(field):
            opportunity("local", f"Проверить и указать ссылку на карточку {label} в профиле",
                        ["profile"], "low", "low", inputs["profile"]["website"])
    return comparisons, findings, opportunities
