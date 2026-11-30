"""Bounded Scrapy traversal and robots/sitemap policy for one site."""

import gzip
import re
import time
from collections import deque
from dataclasses import dataclass, replace
from io import BytesIO
from urllib.parse import urljoin, urlsplit

import scrapy
from lxml import etree
from protego import Protego
from scrapy.http import HtmlResponse, TextResponse

from coce_echo.discovery.normalization import normalize_url

from . import storage
from .extract import extract_html, same_site
from .transport import MAX_BODY, USER_AGENT, checked_url

REDIRECTS = {301, 302, 303, 307, 308}
MAX_SITEMAPS = 10
CHALLENGE = re.compile(r"<title[^>]*>[^<]*(captcha|just a moment|attention required|проверка браузера|проверка безопасности)|"
                       r"<(form|div)\b[^>]*(g-recaptcha|h-captcha|cf-turnstile|captcha-container|form-captcha)", re.I)


@dataclass(frozen=True)
class Visit:
    kind: str
    url: str
    start: str
    depth: int = 0
    redirects: tuple[str, ...] = ()
    origin: str = ""
    elapsed_ms: int = 0


def _origin(url):
    parsed = urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _crawler_key(url):
    # Preserve the destination origin, meaningful path and query parameters.
    normalized = urlsplit(normalize_url(url))
    return f"{_origin(url)}{normalized.path}" + (f"?{normalized.query}" if normalized.query else "")


class SiteSpider(scrapy.Spider):
    name = "coce_echo"

    def __init__(self, db, project_id, scan, **kwargs):
        super().__init__(**kwargs)
        self.db, self.project_id, self.scan_id = db, project_id, scan["id"]
        self.site = scan["site_url"]
        self.settings_for_scan = storage.ScanSettings(**scan["settings"])
        self.pending = deque()
        self.queued = set()
        self.fetched = set()
        self.robots = {}
        self.sitemaps = set()
        self.notes = []
        self.attempted = self.successes = self.failures = 0
        self.blocked = False
        self.delay = self.settings_for_scan.delay
        self.last_response_at = None
        self._enqueue_page(self.site, 0)

    def _note(self, message):
        if len(self.notes) < 40:
            self.notes.append(message)
        storage.update_progress(self.db, self.project_id, self.scan_id, self.attempted, self.notes)

    def _url(self, url, base):
        url = checked_url(urljoin(base, url))
        if not same_site(self.site, url):
            raise ValueError("Адрес вне выбранного сайта.")
        return url

    def _enqueue_page(self, url, depth):
        if depth > self.settings_for_scan.max_depth:
            return
        try:
            url = self._url(url, self.site)
        except ValueError:
            return
        key = _crawler_key(url)
        if key not in self.queued and len(self.queued) < 10000:
            self.queued.add(key)
            self.pending.append(Visit("page", url, url, depth))

    def _enqueue_sitemaps(self, urls, base):
        visits = []
        for href in urls:
            if len(self.sitemaps) >= MAX_SITEMAPS:
                break
            try:
                url = self._url(href, base)
            except ValueError:
                continue
            if url not in self.sitemaps:
                self.sitemaps.add(url)
                visits.append(Visit("sitemap", url, url))
        self.pending.extendleft(reversed(visits))

    def _cancelled(self):
        return storage.get_scan(self.db, self.project_id, self.scan_id)["cancel_requested"]

    def _request(self, visit):
        return scrapy.Request(visit.url, callback=self.received, errback=self.failed, dont_filter=True,
                              meta={"visit": visit, "timeout": self.settings_for_scan.timeout,
                                    "poll_cancel": self._cancelled,
                                    "not_before": (self.last_response_at + self.delay
                                                   if self.last_response_at is not None else 0)})

    def _next(self):
        while self.pending and not self.blocked and not self._cancelled():
            visit = self.pending.popleft()
            if visit.kind == "page":
                if _crawler_key(visit.url) in self.fetched:
                    continue
                if not visit.redirects and self.attempted >= self.settings_for_scan.max_pages:
                    continue
            origin = _origin(visit.url)
            if visit.kind != "robots":
                if origin not in self.robots:
                    self.pending.appendleft(visit)
                    url = origin + "/robots.txt"
                    return self._request(Visit("robots", url, url, origin=origin))
                if visit.kind == "page" and not visit.redirects:
                    self.attempted += 1
                    storage.update_progress(self.db, self.project_id, self.scan_id, self.attempted, self.notes)
                policy = self.robots[origin]
                if policy is None or not policy.can_fetch(visit.url, USER_AGENT):
                    self._note(f"Загрузка запрещена robots.txt: {visit.url}")
                    if visit.kind == "page":
                        self.fetched.add(_crawler_key(visit.url))
                        self._save(visit, error="Загрузка запрещена robots.txt.")
                    continue
            if visit.kind == "page":
                self.fetched.add(_crawler_key(visit.url))
            return self._request(visit)
        return None

    async def start(self):
        if request := self._next():
            yield request

    def _save(self, visit, response=None, data=None, error=""):
        metadata = response.meta if response else {}
        storage.save_page(self.db, self.project_id, self.scan_id, {
            "url": visit.start, "final_url": visit.url, "page_key": _crawler_key(visit.url), "depth": visit.depth,
            "status_code": response.status if response else None, "error": error, "data": data or {},
            "response_bytes": metadata.get("response_bytes"),
            "elapsed_ms": metadata["elapsed_ms"] + visit.elapsed_ms if "elapsed_ms" in metadata else None,
        })
        if error:
            self.failures += 1
        else:
            self.successes += 1

    def _problem(self, visit, message, response=None):
        if visit.kind == "robots":
            self.robots[visit.origin] = None
        if visit.kind == "page":
            self._save(visit, response, error=message)
        else:
            self._note(f"{visit.kind}: {message} ({visit.url})")

    def _redirect(self, visit, response):
        try:
            # Header values are resolved as URLs; every hop goes through the same policy.
            location = response.headers.get(b"Location")
            if not location:
                raise ValueError("Не указан адрес перенаправления.")
            try:
                location = location.decode("utf-8")
            except UnicodeDecodeError:
                location = location.decode("latin-1")
            url = self._url(location, response.url)
            redirects = (*visit.redirects, visit.url)
            if url in redirects or len(redirects) > 5:
                raise ValueError("Цикл или слишком много перенаправлений.")
            self.pending.appendleft(replace(visit, url=url, redirects=redirects,
                                            elapsed_ms=visit.elapsed_ms + response.meta["elapsed_ms"]))
        except ValueError as error:
            self._problem(visit, str(error), response)

    def _read_robots(self, visit, response):
        if response.status in (404, 410):
            rules = ""
        elif response.status == 200 and not isinstance(response, HtmlResponse):
            rules = response.body.decode("utf-8-sig", errors="replace")
        else:
            self._problem(visit, f"Не удалось прочитать правила (HTTP {response.status}).")
            return
        policy = Protego.parse(rules)
        self.robots[visit.origin] = policy
        rate = policy.request_rate(USER_AGENT)
        self.delay = max(self.delay, policy.crawl_delay(USER_AGENT) or 0,
                         rate.seconds / rate.requests if rate and rate.requests > 0 else 0)
        self._note(f"robots.txt: HTTP {response.status} ({visit.origin})")
        self._enqueue_sitemaps([*policy.sitemaps, visit.origin + "/sitemap.xml"], response.url)

    def _read_sitemap(self, visit, response):
        if response.status != 200:
            self._note(f"Sitemap: HTTP {response.status} ({visit.url})")
            return
        try:
            body = response.body
            if body.startswith(b"\x1f\x8b"):
                with gzip.GzipFile(fileobj=BytesIO(body)) as stream:
                    body = stream.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise ValueError("Sitemap превышает 5 МиБ.")
            root = etree.fromstring(body, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
            name = etree.QName(root).localname
            if name not in {"urlset", "sitemapindex"} or root.getroottree().docinfo.doctype:
                raise ValueError("Ожидается XML Sitemap.")
            locs = [element.strip() for element in root.xpath("./*/*[local-name()='loc']/text()") if element.strip()]
            if name == "sitemapindex":
                self._enqueue_sitemaps(locs, response.url)
            else:
                for loc in locs:
                    self._enqueue_page(urljoin(response.url, loc), 1)
            self._note(f"Sitemap: HTTP 200, найдено адресов: {len(locs)} ({visit.url})")
        except (ValueError, etree.XMLSyntaxError, OSError, EOFError) as error:
            self._note(f"Ошибка Sitemap ({visit.url}): {error}")

    def received(self, response):
        self.last_response_at = time.monotonic()
        visit = response.meta["visit"]
        status = response.status
        text = response.text if isinstance(response, TextResponse) else ""
        challenge = response.headers.get(b"Cf-Mitigated") == b"challenge" or CHALLENGE.search(text[:500000])
        if status in (401, 403, 429, 451) or (status == 503 and response.headers.get(b"Retry-After")) or challenge:
            self.blocked = True
            message = f"Сайт ограничил доступ (HTTP {status})."
            self._note(message)
            self._problem(visit, message, response)
        elif status in REDIRECTS:
            self._redirect(visit, response)
        elif visit.kind == "robots":
            self._read_robots(visit, response)
        elif visit.kind == "sitemap":
            self._read_sitemap(visit, response)
        else:
            data = {"x_robots_tag": [value.decode("latin-1") for value in response.headers.getlist(b"X-Robots-Tag")]}
            error = f"HTTP {status}" if status >= 400 else ""
            if isinstance(response, HtmlResponse):
                try:
                    data.update(extract_html(text, response.url, self.site))
                except Exception:
                    self.logger.exception("HTML extraction failed")
                    error = error or "Ошибка извлечения HTML."
            elif not error:
                error = "Ответ не является HTML."
            links = data.pop("followable_links", [])
            directives = set(re.findall(r"[a-z]+", " ".join(data.get("meta_robots", []) + data["x_robots_tag"]).lower()))
            self._save(visit, response, data, error)
            if not error and directives.isdisjoint({"nofollow", "none"}):
                for url in links:
                    self._enqueue_page(url, visit.depth + 1)
        return self._next()

    def failed(self, failure):
        self.last_response_at = time.monotonic()
        visit = failure.request.meta["visit"]
        if not self._cancelled():
            self._problem(visit, str(failure.value) or "Не удалось загрузить адрес.")
        return self._next()

    def closed(self, reason):
        status = "completed"
        if reason != "finished" or self.blocked or self.failures or not self.successes:
            status = "partial" if self.successes else "failed"
        storage.finish_scan(self.db, self.project_id, self.scan_id, status, self.notes)
