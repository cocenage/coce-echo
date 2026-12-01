"""Compare consecutive observed evidence; unknown new fields are not deletions."""

import json
from collections import defaultdict
from urllib.parse import urlsplit

from coce_echo.crawler import storage as crawler
from coce_echo.discovery import registry
from coce_echo import research


def _known(value):
    if isinstance(value, dict):
        return any(_known(item) for item in value.values())
    return value not in (None, "", [], {})


def _changed(before, after):
    if not _known(after):
        return False
    return json.dumps(before, ensure_ascii=False, sort_keys=True) != json.dumps(after, ensure_ascii=False, sort_keys=True)


def research_changes(db, pid, organization_id=None):
    sources = {row["id"]: row for row in registry.list_sources(db, pid)
               if organization_id is None or row["organization_id"] == organization_id}
    grouped = defaultdict(list)
    for row in research.list_results(db, pid):
        if row["source_id"] in sources:
            grouped[row["source_id"]].append(row)
    found = []
    for sid, observations in grouped.items():
        observations.sort(key=lambda row: (row["researched_at"], row["id"]))
        for before, after in zip(observations, observations[1:]):
            for field, new in after["facts"].items():
                old = before["facts"].get(field)
                if not _changed(old, new):
                    continue
                found.append({"kind": "research", "field": field, "before": old, "after": new,
                              "observed_on": after["researched_at"][:10], "source_url": sources[sid]["original_url"],
                              "source_id": sid, "organization_id": sources[sid]["organization_id"],
                              "evidence": f"research:{before['id']} → research:{after['id']}"})
    return found


def _pages(db, pid, scan_id):
    return {registry.normalize_url(row["final_url"]): row for row in crawler.list_pages(db, pid, scan_id)
            if 200 <= (row["status_code"] or 0) < 300 and not row["error"] and row["data"]}


def crawler_changes(db, pid, organization_id=None):
    sources = [row for row in registry.list_sources(db, pid) if row["source_type"] == "website"
               and (organization_id is None or row["organization_id"] == organization_id)]
    scans = [row for row in crawler.list_scans(db, pid) if not row["excluded_from_analysis"]
             and row["status"] in {"completed", "partial"}]
    found = []
    for source in sources:
        host = urlsplit(source["original_url"]).hostname
        observations = sorted((row for row in scans if urlsplit(row["site_url"]).hostname == host),
                              key=lambda row: (row["created_at"], row["id"]))
        for before, after in zip(observations, observations[1:]):
            old_pages, new_pages = _pages(db, pid, before["id"]), _pages(db, pid, after["id"])
            if not old_pages:
                continue
            for url, page in new_pages.items():
                evidence = f"scan:{before['id']} → scan:{after['id']}/page:{page['id']}"
                if url not in old_pages:
                    found.append({"kind": "crawler", "field": "new_page", "before": None,
                                  "after": page["final_url"], "observed_on": after["created_at"][:10],
                                  "source_url": source["original_url"], "source_id": source["id"],
                                  "organization_id": source["organization_id"], "evidence": evidence})
                    continue
                old = old_pages[url]
                for field in ("title", "description", "headings", "internal_links", "images"):
                    previous, current = old["data"].get(field), page["data"].get(field)
                    if _changed(previous, current):
                        found.append({"kind": "crawler", "field": field, "before": previous, "after": current,
                                      "observed_on": after["created_at"][:10], "source_url": page["final_url"],
                                      "source_id": source["id"], "organization_id": source["organization_id"],
                                      "evidence": f"scan:{before['id']}/page:{old['id']} → scan:{after['id']}/page:{page['id']}"})
    return found


def source_changes(db, pid, organization_id=None):
    grouped = defaultdict(list)
    for row in registry.list_sources(db, pid):
        if row["organization_id"] is not None and (organization_id is None or row["organization_id"] == organization_id):
            grouped[row["organization_id"]].append(row)
    found = []
    for oid, sources in grouped.items():
        sources.sort(key=lambda row: (row["added_at"], row["id"]))
        for row in sources[1:]:
            found.append({"kind": "source", "field": "new_source", "before": None,
                          "after": row["original_url"], "observed_on": row["added_at"][:10],
                          "source_url": row["original_url"], "source_id": row["id"],
                          "organization_id": oid, "evidence": f"source:{row['id']}"})
    return found


def all_changes(db, pid, organization_id=None):
    return sorted([*research_changes(db, pid, organization_id), *crawler_changes(db, pid, organization_id),
                   *source_changes(db, pid, organization_id)],
                  key=lambda row: (row["observed_on"], row["source_id"], row["field"]), reverse=True)
