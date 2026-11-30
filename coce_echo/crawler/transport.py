"""HTTP-only Scrapy transport. Resolve, verify and pin each TCP connection."""

import asyncio
import gzip
import http.client
import ipaddress
import socket
import ssl
import threading
import time
from io import BytesIO
from urllib.parse import urlsplit, urlunsplit

from scrapy.http import Headers
from scrapy.responsetypes import responsetypes

from coce_echo.discovery.normalization import normalize_url

USER_AGENT = "CoceEcho/0.3"
MAX_BODY = 5 * 1024 * 1024
NAT64_PREFIXES = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def _public(address):
    ip = ipaddress.ip_address(address)
    if (not ip.is_global or ip.is_multicast or ip.is_reserved
            or (ip.version == 6 and (ip.is_site_local or ip.ipv4_mapped or ip.sixtofour or ip.teredo
                                    or any(ip in prefix for prefix in NAT64_PREFIXES)))):
        raise ValueError("Разрешены только публичные IP-адреса.")
    return ip


def checked_url(url):
    """Validate syntax without rewriting the network destination."""
    url = url.strip()
    normalize_url(url)  # Reuse Discovery's syntax checks, retaining the host and path below.
    parts = urlsplit(url)
    host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    if "%" in host or parts.port == 0 or (("." not in host and ":" not in host)
                                           or host.rstrip(".").endswith((".localhost", ".local"))):
        raise ValueError("Введите публичный HTTP(S) адрес сайта.")
    try:
        ipaddress.ip_address(host.rstrip("."))
    except ValueError:
        pass
    else:
        _public(host.rstrip("."))
    authority = f"[{host}]" if ":" in host else host
    if parts.port not in (None, 443 if parts.scheme == "https" else 80):
        authority += f":{parts.port}"
    return urlunsplit((parts.scheme, authority, parts.path or "/", parts.query, ""))


def resolve_public(host, port):
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(str(_public(row[4][0])) for row in answers))
    if not addresses:
        raise ValueError("DNS не вернул публичный адрес.")
    return addresses


def _download(request, parts, port, addresses, started, timeout):
    remaining = timeout - (time.monotonic() - started)
    if remaining <= 0:
        raise TimeoutError("Истекло время ожидания DNS.")

    conn = http.client.HTTPConnection(parts.hostname, port, timeout=remaining)
    if parts.scheme == "https":
        conn.default_port = 443
    conn.auto_open = False
    active_socket = None
    expired = threading.Event()

    def connect_pinned():
        nonlocal active_socket
        for ip in addresses:
            remaining = timeout - (time.monotonic() - started)
            if expired.is_set() or remaining <= 0:
                raise TimeoutError("Истекло время загрузки.")
            active_socket = socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM)
            active_socket.settimeout(remaining)
            try:
                active_socket.connect((ip, port))
                return active_socket
            except OSError as error:
                connection_error = error
                active_socket.close()
        raise connection_error

    def interrupt():
        expired.set()
        if active_socket is not None:
            try:
                active_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    timer = threading.Timer(remaining, interrupt)
    timer.daemon = True
    timer.start()
    try:
        active_socket = connect_pinned()
        if parts.scheme == "https":
            context = ssl.create_default_context()
            active_socket = context.wrap_socket(active_socket, server_hostname=parts.hostname,
                                                do_handshake_on_connect=False)
            active_socket.settimeout(max(0.001, timeout - (time.monotonic() - started)))
            active_socket.do_handshake()
        conn.sock = active_socket
        if expired.is_set():
            raise TimeoutError("Истекло время загрузки.")
        target = urlunsplit(("", "", parts.path, parts.query, ""))
        conn.request("GET", target, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity", "Connection": "close"})
        with conn.getresponse() as raw:
            headers = Headers()
            for key, value in raw.getheaders():
                headers.appendlist(key, value.encode("latin-1"))
            # A redirect is handled by the spider and never followed by the transport.
            body = b"" if raw.status in (301, 302, 303, 307, 308) else raw.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise ValueError("Ответ превышает 5 МиБ.")
            if expired.is_set():
                raise TimeoutError("Истекло время загрузки.")
            request.meta["response_bytes"] = len(body)
            request.meta["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            coding = headers.get(b"Content-Encoding", b"").lower()
            if not body:
                pass
            elif coding == b"gzip":
                with gzip.GzipFile(fileobj=BytesIO(body)) as stream:
                    body = stream.read(MAX_BODY + 1)
                if len(body) > MAX_BODY:
                    raise ValueError("Распакованный ответ превышает 5 МиБ.")
            elif coding not in (b"", b"identity"):
                raise ValueError("Неподдерживаемое кодирование ответа.")
            headers.pop(b"Content-Encoding", None)
            cls = responsetypes.from_args(headers=headers, url=request.url, body=body)
            return cls(url=request.url, status=raw.status, headers=headers, body=body, request=request)
    finally:
        timer.cancel()
        conn.close()
        if active_socket is not None:
            active_socket.close()


class PublicHttpHandler:
    lazy = True

    async def download_request(self, request):
        while (remaining := request.meta["not_before"] - time.monotonic()) > 0:
            if request.meta["poll_cancel"]():
                raise InterruptedError("Сканирование отменено.")
            await asyncio.sleep(min(remaining, 0.2))
        if request.meta["poll_cancel"]():
            raise InterruptedError("Сканирование отменено.")
        parts = urlsplit(checked_url(request.url))
        port = parts.port or (443 if parts.scheme == "https" else 80)
        timeout = request.meta["timeout"]
        started = time.monotonic()
        addresses = await asyncio.wait_for(asyncio.to_thread(resolve_public, parts.hostname, port), timeout)
        if request.meta["poll_cancel"]():
            raise InterruptedError("Сканирование отменено.")
        return await asyncio.to_thread(_download, request, parts, port, addresses, started, timeout)

    async def close(self):
        pass
