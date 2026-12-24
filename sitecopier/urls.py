"""Работа с адресами: приведение к единому виду, определение сайта и расширения."""
from fnmatch import fnmatch
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit


def host_looks_valid(host):
    """Похоже ли имя сайта на настоящее: домен, IPv4 или IPv6, без пробелов и посторонних знаков."""
    if not host:
        return False
    host = host.lower()
    if ":" in host:                                     # адрес IPv6
        return all(ch in "0123456789abcdef.:" for ch in host)
    return all(label and all(ch.isalnum() or ch in "-_" for ch in label) for label in host.split("."))


def clean_input_url(text):
    """Адрес, введённый пользователем: убирает пробелы, добавляет https://, если схемы нет.

    Возвращает пустую строку, если это не адрес сайта (нет имени сайта или в нём пробелы).
    """
    text = (text or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not host_looks_valid(host):
        return ""
    # urljoin с пустой относительной частью убирает «.» и «..» из пути
    return urljoin(text, "")


def is_http(url):
    try:
        return urlsplit(url).scheme.lower() in ("http", "https")
    except ValueError:
        return False


def strip_fragment(url):
    """Адрес без части после #."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def fragment_of(url):
    try:
        return urlsplit(url).fragment
    except ValueError:
        return ""


def host_of(url):
    """Имя сайта (хост) в нижнем регистре, без «www.»."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def param_ignored(name, patterns):
    """Подходит ли имя параметра под шаблон вида utm_* (регистр не важен)."""
    name = name.lower()
    return any(fnmatch(name, pattern.strip().lower()) for pattern in patterns if pattern.strip())


def canonical(url, ignore_params=()):
    """Единый вид адреса для сравнения: без #, с сортировкой параметров и без лишних параметров."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return url
    try:
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return url
    netloc = host[4:] if host.startswith("www.") else host
    if ":" in netloc:                               # адрес IPv6 записывается в квадратных скобках
        netloc = "[" + netloc + "]"
    default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    if port and not default_port:
        netloc += ":%d" % port
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not param_ignored(k, ignore_params)]
    pairs.sort()
    return urlunsplit((scheme, netloc, parts.path or "/", urlencode(pairs), ""))


def resolve(base_url, value):
    """Полный адрес ссылки с учётом адреса (или <base>) страницы."""
    value = (value or "").strip()
    if not value or value.startswith("#"):
        return ""
    try:
        return urljoin(base_url, value)
    except ValueError:
        return ""


def extension_of(url):
    """Расширение файла в адресе (без точки, в нижнем регистре) или пустая строка."""
    try:
        path = unquote(urlsplit(url).path)
    except ValueError:
        return ""
    name = path.rsplit("/", 1)[-1]
    if "." not in name[1:]:
        return ""
    return name.rsplit(".", 1)[-1].lower()


def short(url, limit=90):
    """Краткая запись адреса для журнала: путь с параметрами, без названия сайта."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url[:limit]
    text = parts.path or "/"
    if parts.query:
        text += "?" + parts.query
    return text if len(text) <= limit else text[:limit - 1] + "…"
