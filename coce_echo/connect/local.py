"""Edit selected static HTML spans while preserving the surrounding bytes."""

import codecs
import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path, PureWindowsPath
from urllib.parse import urljoin

from coce_echo.crawler.transport import checked_url
from coce_echo.discovery.normalization import normalize_url

FIELDS = {"title", "description", "h1", "h2", "h3", "alt", "canonical", "schema"}
MAX_FILE = 2 * 1024 * 1024
_TEMPLATE = re.compile(r"<\?|<%|\{\{|\{%|\{#|<!--\s*#|<!doctype[^>]*\[", re.I)
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _stat(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Ссылка или точка перенаправления недопустима: {path.name}.")
    return info


def root_path(value):
    path = Path(value)
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")) or path == path.parent:
        raise ValueError("Укажите абсолютный путь к локальной папке проекта.")
    if ".." in path.parts or any(not stat.S_ISDIR(_stat(part).st_mode) for part in (*reversed(path.parents), path)):
        raise ValueError("Разрешённая папка должна существовать и не содержать ссылок.")
    return path


def target(root, relative):
    relative = relative.replace("\\", "/")
    parts = relative.split("/")
    if any(not part or part in {".", ".."} or part.endswith((".", " "))
           or PureWindowsPath(part).is_reserved() or re.search(r'[:*?"<>|\x00-\x1f]', part) for part in parts):
        raise ValueError("Введите относительный путь к файлу внутри разрешённой папки.")
    path = root_path(root)
    for part in parts[:-1]:
        path /= part
        if not stat.S_ISDIR(_stat(path).st_mode):
            raise ValueError("Промежуточный путь должен быть папкой.")
    path /= parts[-1]
    if path.suffix.lower() not in {".html", ".htm"}:
        raise ValueError("Поддерживаются только файлы .html и .htm.")
    info = _stat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
        raise ValueError("Нужен обычный HTML-файл без жёстких ссылок, размером до 2 МиБ.")
    return path, info


def read(root, relative):
    path, info = target(root, relative)
    with path.open("rb") as stream:
        current = os.fstat(stream.fileno())
        if not os.path.samestat(info, current) or current.st_nlink != 1:
            raise ValueError("Файл был заменён во время чтения.")
        raw = stream.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ValueError("HTML-файл превышает 2 МиБ.")
    return raw


@contextmanager
def _lock_parents(path):
    """Keep Windows directories from being renamed while replacing a checked path."""
    if os.name != "nt":
        yield
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_directory = kernel.CreateFileW
    open_directory.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_directory.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    invalid = wintypes.HANDLE(-1).value
    handles = []
    try:
        for directory in reversed(path.parents):
            handle = open_directory(str(directory), 0x80, 3, None, 3, 0x02200000, None)
            if handle == invalid:
                raise ctypes.WinError(ctypes.get_last_error())
            handles.append(handle)
            if not stat.S_ISDIR(_stat(directory).st_mode):
                raise ValueError("Разрешённая папка изменилась.")
        yield
    finally:
        for handle in reversed(handles):
            close(handle)


def replace(root, relative, expected, raw):
    path, info = target(root, relative)
    with _lock_parents(path):
        _replace_checked(root, relative, expected, raw, path, info)


def _replace_checked(root, relative, expected, raw, path, info):
    if digest(read(root, relative)) != expected:
        raise ValueError(f"Контрольная сумма изменилась: {relative}.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".coce-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, stat.S_IMODE(info.st_mode))
        checked, current = target(root, relative)
        if not os.path.samestat(info, current) or digest(read(root, relative)) != expected:
            raise ValueError(f"Файл изменился перед записью: {relative}.")
        os.replace(temporary, checked)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Document(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.lines = [0, *(match.end() for match in re.finditer("\n", source))]
        self.nodes = []
        self.stack = []
        self.feed(source)
        self.close()
        if self.stack or len(self.find("head")) != 1 or len(self.find("html")) != 1 or len(self.find("body")) != 1:
            raise ValueError("Нужен статический HTML с явно закрытыми тегами, head и body.")

    def source_offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def _open(self, tag, attrs, closed):
        attributes = dict(attrs)
        if (len(attributes) != len(attrs) or tag in {"template", "noscript"}
                or any(not re.fullmatch(r"[a-z0-9_-]+", name)
                       or name.startswith(("on", "v-", "ng-", "data-react")) for name in attributes)
                or (tag == "script" and (attributes.get("type") != "application/ld+json" or "src" in attributes))):
            raise ValueError("Обнаружен скрипт, шаблон, директива или неоднозначный атрибут.")
        start = self.source_offset()
        node = {"tag": tag, "attrs": attributes, "start": start, "open_end": start + len(self.get_starttag_text()),
                "parent": self.stack[-1]["tag"] if self.stack else None,
                "close": None, "self_closed": closed}
        self.nodes.append(node)
        if tag not in _VOID:
            if closed:
                raise ValueError("Самозакрывающийся тег недопустим для этого HTML.")
            self.stack.append(node)

    def handle_starttag(self, tag, attrs):
        self._open(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._open(tag, attrs, True)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1]["tag"] != tag:
            raise ValueError("В HTML обнаружена неоднозначная вложенность тегов.")
        self.stack.pop()["close"] = self.source_offset()

    def find(self, tag, predicate=lambda attrs: True):
        return [node for node in self.nodes if node["tag"] == tag and predicate(node["attrs"])]

    def content(self, node):
        return self.source[node["open_end"]:node["close"]]


def json_ld(value):
    def reject_constant(value):
        raise ValueError(f"Недопустимое значение JSON-LD: {value}.")

    parsed = json.loads(value, parse_constant=reject_constant)
    objects = parsed if isinstance(parsed, list) else [parsed]
    if not objects or any(not isinstance(item, dict) or not item for item in objects):
        raise ValueError("JSON-LD должен содержать объект или массив объектов.")
    return objects


def _tag(node, attribute, value):
    attributes = {**node["attrs"], attribute: value}
    pairs = [name if item is None else f'{name}="{escape(item, quote=True)}"' for name, item in attributes.items()]
    suffix = " />" if node["self_closed"] else ">"
    return "<" + " ".join([node["tag"], *pairs]) + suffix


def _edit(doc, row):
    field, original, proposed = row["field"], row["basis"]["original"], row["proposed"]
    if field not in FIELDS or row["platform"] != "website":
        raise ValueError("Поле доступно только для ручного внедрения или экспорта.")
    head = doc.find("head")[0]["close"]
    base = doc.find("base", lambda attrs: bool(attrs.get("href")))
    if len(base) > 1:
        raise ValueError("Несколько тегов base.")
    url = urljoin(row["target"], base[0]["attrs"]["href"]) if base else row["target"]
    if field in {"title", "h1", "h2", "h3"}:
        nodes = doc.find(field)
        if len(nodes) != 1 or "<" in doc.content(nodes[0]):
            raise ValueError("Нужен единственный заголовок с простым текстом.")
        node = nodes[0]
        current = unescape(doc.content(node)).strip()
        expected = current if field == "title" else [current]
        replacement = (node["open_end"], node["close"], escape(proposed, quote=False))
    elif field == "schema":
        nodes = doc.find("script")
        if len(nodes) > 1:
            raise ValueError("Несколько блоков JSON-LD требуют ручной проверки.")
        expected = json_ld(doc.content(nodes[0])) if nodes else []
        original = original.get("json-ld") if isinstance(original, dict) else None
        objects = json_ld(proposed)
        value = json.dumps(objects[0] if len(objects) == 1 else objects, ensure_ascii=False, allow_nan=False)
        value = value.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        replacement = ((nodes[0]["open_end"], nodes[0]["close"], value) if nodes else
                       (head, head, '<script type="application/ld+json">' + value + '</script>'))
    else:
        if field == "description":
            nodes = doc.find("meta", lambda attrs: (attrs.get("name") or "").lower() == "description")
            attribute = "content"
            new = '<meta name="description" content="{}">'
        elif field == "canonical":
            nodes = doc.find("link", lambda attrs: "canonical" in (attrs.get("rel") or "").lower().split())
            attribute = "href"
            proposed = checked_url(proposed)
            new = '<link rel="canonical" href="{}">'
        else:
            def matches(attrs):
                src = attrs.get("src") or attrs.get("data-src")
                if not src:
                    return False
                try:
                    return normalize_url(urljoin(url, src)) == row["subject"]
                except ValueError:
                    return False
            nodes = doc.find("img", matches)
            attribute = "alt"
            if not nodes:
                raise ValueError("Изображение из аудита не найдено.")
        if len(nodes) > 1:
            raise ValueError("Целевой HTML-элемент неоднозначен.")
        node = nodes[0] if nodes else None
        current = node["attrs"].get(attribute) if node else None
        if field == "alt":
            expected = {"alt": current}
        elif field == "canonical":
            expected = urljoin(url, current).split("#", 1)[0] if current else ""
        else:
            expected = (current or "").strip()
        replacement = ((node["start"], node["open_end"], _tag(node, attribute, proposed)) if node
                       else (head, head, new.format(escape(proposed, quote=True))))
    if original != expected:
        raise ValueError("Исходное значение HTML отличается от наблюдения Optimizer.")
    return replacement


def edit(raw, rows):
    source = raw.decode("utf-8-sig")
    if _TEMPLATE.search(source) or "\0" in source:
        raise ValueError("Обнаружена шаблонная разметка. Используйте ручное внедрение.")
    doc = Document(source)
    edits = sorted(_edit(doc, row) for row in rows)
    end = -1
    for start, stop, _ in edits:
        if start < end:
            raise ValueError("Две правки затрагивают один участок HTML.")
        end = stop
    for start, stop, value in reversed(edits):
        source = source[:start] + value + source[stop:]
    output = (codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b"") + source.encode("utf-8")
    if len(output) > MAX_FILE:
        raise ValueError("Результат превышает 2 МиБ.")
    return output
