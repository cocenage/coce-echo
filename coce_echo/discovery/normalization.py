"""Pure, conservative identity normalization; never performs network requests."""

import ipaddress
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING = {'gclid', 'dclid', 'fbclid', 'yclid', 'ymclid', '_openstat', 'mc_cid', 'mc_eid'}


def normalize_url(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError('URL должен быть строкой.')
    value = value.strip()
    if not value or any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value:
        raise ValueError('Введите корректный HTTP(S) URL без пробелов.')
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() not in {'http', 'https'} or not parts.hostname:
            raise ValueError
        if parts.username is not None or parts.password is not None:
            raise ValueError
        host = parts.hostname.rstrip('.').encode('idna').decode('ascii').lower()
        if ':' in host:
            host = '[' + str(ipaddress.IPv6Address(host)) + ']'
        else:
            if host.startswith('www.'):
                host = host[4:]
            if len(host) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.')):
                raise ValueError
        port = parts.port
        scheme = parts.scheme.lower()
        if port is not None and (scheme, port) not in {('http', 80), ('https', 443)}:
            host += f':{port}'
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if not k.casefold().startswith('utm_') and k.casefold() not in _TRACKING]
        return urlunsplit((scheme, host, parts.path or '/', urlencode(query), ''))
    except (ValueError, UnicodeError) as exc:
        raise ValueError('Введите корректный HTTP(S) URL.') from exc


def text_key(value: str) -> str:
    value = unicodedata.normalize('NFKC', value).casefold().replace('ё', 'е')
    return ' '.join(''.join(c if c.isalnum() else ' ' for c in value).split())
