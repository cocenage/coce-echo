"""Read page content from the downloaded HTML without fetching more resources."""

import logging
from urllib.parse import urljoin, urlsplit

import extruct
import trafilatura
from bs4 import BeautifulSoup

from .transport import USER_AGENT, checked_url

logger = logging.getLogger(__name__)


def _link(base, href):
    if href and href.strip() and not href.lstrip().startswith("#"):
        try:
            url = urljoin(base, href.strip())
            if urlsplit(url).scheme in ("http", "https"):
                return url.split("#", 1)[0]
        except ValueError:
            pass
    return ""


def same_site(start, candidate):
    start, candidate = (urlsplit(url) for url in (start, candidate))
    start_host = start.hostname.rstrip(".").removeprefix("www.")
    host = candidate.hostname.rstrip(".").removeprefix("www.")
    start_default = 443 if start.scheme == "https" else 80
    default = 443 if candidate.scheme == "https" else 80
    if start_host != host:
        return False
    if start.port not in (None, start_default):
        return (start.scheme, start.port, start.hostname) == (candidate.scheme, candidate.port, candidate.hostname)
    return candidate.port in (None, default)


def extract_html(html, url, site_url=None):
    soup = BeautifulSoup(html, "html.parser")
    base_tag = soup.find("base", href=True)
    base = (_link(url, base_tag["href"]) if base_tag else "") or url
    meta = {}
    for tag in soup.find_all("meta", attrs={"name": True, "content": True}):
        meta.setdefault(tag["name"].lower(), []).append(tag["content"].strip())
    canonicals = soup.find_all("link", rel=lambda value: value and value.lower() == "canonical")
    canonical = next((tag for tag in canonicals if tag.has_attr("href")), None)
    internal, external, followable = [], [], []
    seen = set()
    eligible = set()
    for tag in soup.find_all("a", href=True):
        link = _link(base, tag["href"])
        if link:
            already_seen = link in seen
            seen.add(link)
            try:
                internal_link = same_site(site_url or url, checked_url(link))
            except ValueError:
                internal_link = False
            if not already_seen:
                (internal if internal_link else external).append(link)
            if internal_link and link not in eligible and "nofollow" not in [rel.lower() for rel in tag.get("rel", [])]:
                eligible.add(link)
                followable.append(link)
    images = []
    for tag in soup.find_all("img"):
        if link := _link(base, tag.get("src") or tag.get("data-src")):
            images.append({"url": link, "alt": tag.get("alt")})

    warnings = []
    try:
        text = trafilatura.extract(html, url=url, include_comments=False, favor_recall=True) or ""
    except Exception:
        logger.debug("Main text extraction failed", exc_info=True)
        warnings.append("Не удалось извлечь основной текст.")
        text = ""
    structured = {}
    for syntax in ("json-ld", "microdata", "rdfa"):
        try:
            structured.update(extruct.extract(html, base_url=base, syntaxes=[syntax]))
        except Exception:
            logger.debug("Structured data extraction failed: %s", syntax, exc_info=True)
            structured[syntax] = []
            warnings.append(f"Не удалось разобрать разметку {syntax}.")
    return {
        "title": soup.title.get_text(" ", strip=True) if soup.title else "",
        "description": next(iter(meta.get("description", [])), ""),
        "headings": {name: [tag.get_text(" ", strip=True) for tag in soup.find_all(name)]
                     for name in ("h1", "h2", "h3")},
        "text": text, "internal_links": internal, "external_links": external,
        "followable_links": followable,
        "images": images, "canonical": _link(base, canonical["href"]) if canonical else "",
        "seo_element_counts": {"title": len(soup.find_all("title")), "canonical": len(canonicals),
                               "description": sum((tag.get("name") or "").lower() == "description"
                                                  for tag in soup.find_all("meta"))},
        "meta_robots": meta.get("robots", []) + meta.get(USER_AGENT.split("/")[0].lower(), []), "structured_data": structured, "warnings": warnings,
    }
