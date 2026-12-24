"""Поиск и замена ссылок в HTML-страницах и таблицах стилей.

Обработчик (handler) — это функция handler(адрес, тип_ссылки), которая вызывается для каждой
найденной ссылки. Она возвращает:
    None          — оставить ссылку как есть;
    строку        — записать вместо ссылки;
    NEUTRALIZE    — файл пропущен по выбору пользователя, ссылку на него убрать.
Типы ссылок: nav (переход на страницу), res (подключаемый файл: стили, скрипт),
embed (встроенный файл), image / audio / video (встроенный файл известного типа),
script (полный адрес внутри текста <script>: новые адреса из скриптов не собираются,
ссылка меняется только на уже сохранённый файл, иначе остаётся адресом сайта).

Ссылки переписываются дважды: когда файл только сохранён (известны файлы, сохранённые раньше)
и в конце копирования (известны все). Поэтому относительная ссылка, которая уже ведёт
на существующий файл копии, больше не меняется: параметр local_dir — папка сохранённого файла.
"""
import os
import re
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup
from bs4.element import XMLProcessingInstruction

from .urls import is_http

NEUTRALIZE = object()

_URL_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
# Адрес в атрибуте записан с кавычками, экранированными как в JavaScript: \"/images/i.gif\".
# Так бывает, когда страницу собрали с лишними обратными косыми чертами: браузер считает
# кавычки частью адреса и картинки не загружает. Настоящий адрес — между кавычками.
_ESCAPED_QUOTES = re.compile(r"""^\\(["'])(.*)\\\1$""", re.S)
# Полный адрес внутри текста скрипта
_SCRIPT_URL = re.compile(r"""https?://[^\s"'`<>\\]+""", re.I)
_URL_TAIL = ".,;:!?'\""                 # эти знаки в конце совпадения чаще относятся к коду, а не к адресу

# Прозрачная точечная картинка 1x1: ставится на место пропущенных изображений,
# чтобы браузер не показывал «битую» картинку и не запрашивал её из интернета.
PLACEHOLDER_IMAGE = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

# тег -> {атрибут: тип ссылки}
TAG_ATTRS = {
    "a": {"href": "nav"},
    "area": {"href": "nav"},
    "frame": {"src": "nav"},
    "iframe": {"src": "nav"},
    "link": {"href": "res"},
    "script": {"src": "res"},
    "img": {"src": "embed", "srcset": "embed"},
    "source": {"src": "embed", "srcset": "embed"},
    "audio": {"src": "embed"},
    "video": {"src": "embed", "poster": "embed"},
    "track": {"src": "embed"},
    "embed": {"src": "embed"},
    "object": {"data": "embed"},
    "input": {"src": "embed"},
    "body": {"background": "embed"},
    "td": {"background": "embed"},
    "th": {"background": "embed"},
    "table": {"background": "embed"},
}

_IMAGE_TAGS = {"img", "input", "body", "td", "th", "table"}
_SOURCE_PARENT = {"picture": "image", "video": "video", "audio": "audio"}

_CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]*?))\s*\)""", re.I | re.S)
_CSS_IMPORT = re.compile(r"""@import\s+(["'])(.*?)\1""", re.I | re.S)
_REFRESH_URL = re.compile(r"^\s*[\d.]*\s*;?\s*url\s*=\s*(.+)$", re.I | re.S)
_CHARSET_IN_CONTENT = re.compile(r"""(charset\s*=\s*["']?)[\w.-]+""", re.I)
_XML_ENCODING = re.compile(r"""(encoding\s*=\s*["'])[^"']*(["'])""", re.I)
_TEMPLATE_MARKS = ("{{", "<%", "{$", "%7B")

# Имена символов HTML («amp», «sect;» …) и их особый случай в атрибутах тегов.
# В адресе page.php?id=1&section=2 браузер не превращает «&sect» в знак параграфа: после имени
# без точки с запятой стоят буква или знак «=». Штатный разборщик Python это правило пропускает
# и портит адрес, поэтому такие «&» перед разбором заменяются на «&amp;».
from html.entities import html5 as _HTML5_ENTITIES  # noqa: E402

_ENTITY_NAMES = frozenset(_HTML5_ENTITIES)
_LEGACY_NAMES = frozenset(name for name in _HTML5_ENTITIES if not name.endswith(";"))
_NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")
_RAW_TEXT_TAGS = {"script": "script", "style": "style"}


def _browser_keeps_ampersand(text, amp):
    """True, если браузер оставит «&» на позиции amp внутри тега как есть, а не как начало символа."""
    pos = amp + 1
    if text[pos:pos + 1] == "#":                      # ссылка на номер символа: разбирается одинаково
        return False
    end = pos
    while end < len(text) and text[end] in _NAME_CHARS:
        end += 1
    for size in range(end - pos, 0, -1):
        name = text[pos:pos + size]
        if name + ";" in _ENTITY_NAMES and text[pos + size:pos + size + 1] == ";":
            return False                              # имя с точкой с запятой — символ
        if name in _LEGACY_NAMES:                     # имя без точки с запятой
            following = text[pos + size:pos + size + 1]
            return following == "=" or following in _NAME_CHARS
    return True                                       # имени символа нет


def _fix_tag_ampersands(tag):
    """Заменяет «&» на «&amp;» там, где браузер не разбирает его как символ."""
    out, index = [], 0
    while True:
        amp = tag.find("&", index)
        if amp < 0:
            out.append(tag[index:])
            return "".join(out)
        out.append(tag[index:amp])
        index = amp + 1
        out.append("&amp;" if _browser_keeps_ampersand(tag, amp) else "&")


def _tag_end(text, start):
    """Индекс за закрывающей «>» тега, начавшегося на позиции start; −1, если это не тег."""
    following = text[start + 1:start + 2]
    if not (following.isalpha() or following in "/!?"):
        return -1
    if text.startswith("<!--", start):                # комментарий заканчивается «-->»
        close = text.find("-->", start + 4)
        return len(text) if close < 0 else close + 3
    quote = None
    for pos in range(start + 1, len(text)):
        char = text[pos]
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == ">":
            return pos + 1
    return len(text)


def _protect_ampersands(text):
    """Правит «&» внутри тегов; текст между тегами и содержимое <script>, <style> не трогает."""
    out, index = [], 0
    while True:
        start = text.find("<", index)
        if start < 0:
            break
        end = _tag_end(text, start)
        if end < 0:                                   # «a < b» в тексте
            out.append(text[index:start + 1])
            index = start + 1
            continue
        out.append(text[index:start])
        out.append(_fix_tag_ampersands(text[start:end]))
        index = end
        name = re.match(r"<([A-Za-z]+)", text[start:])
        if name and name.group(1).lower() in _RAW_TEXT_TAGS:      # до закрывающего тега — исходный текст
            close = re.compile(r"</\s*%s" % name.group(1), re.I).search(text, end)
            index = len(text) if close is None else close.start()
            out.append(text[end:index])
    out.append(text[index:])
    return "".join(out)


def _leads_to_saved_file(value, local_dir):
    """True, если относительная ссылка уже ведёт на файл копии: такая ссылка была переписана раньше."""
    if local_dir is None or not value or value.startswith("//") or _URL_SCHEME.match(value):
        return False
    try:
        path = unquote(urlsplit(value).path)
        return bool(path) and os.path.isfile(os.path.normpath(os.path.join(local_dir, path)))
    except ValueError:
        return False


def _apply(handler, base_url, value, kind, local_dir=None):
    """Развязывает ссылку с адресом страницы и передаёт обработчику."""
    value = (value or "").strip()
    if not value or value.startswith("#") or any(mark in value for mark in _TEMPLATE_MARKS):
        return None
    escaped = _ESCAPED_QUOTES.match(value)
    if escaped:
        value = escaped.group(2)
    if _leads_to_saved_file(value, local_dir):
        return None                                   # уже ведёт на сохранённый файл
    url = urljoin(base_url, value)
    if not is_http(url):
        return None                                   # mailto:, javascript:, data: и т. п.
    return handler(url, kind)


def _kind_for(tag, attr, kind):
    """Уточняет тип ссылки по тегу (например, что <img src> — это картинка)."""
    if kind != "embed":
        return kind
    name = tag.name
    if attr == "poster" or name in _IMAGE_TAGS:
        return "image"
    if name in ("audio", "video"):
        return name
    if name == "source" and tag.parent is not None:
        return _SOURCE_PARENT.get(tag.parent.name, "embed")
    return "embed"


def _process_srcset(tag, attr, base_url, handler, kind, local_dir=None):
    """Обрабатывает srcset: «адрес 1x, адрес 2x»."""
    value = tag.get(attr)
    if not value or "data:" in value:
        return
    candidates, changed = [], False
    for candidate in value.split(","):
        words = candidate.split()
        if not words:
            continue
        new = _apply(handler, base_url, words[0], kind, local_dir)
        if new is NEUTRALIZE:
            changed = True
            continue
        if new is not None:
            words[0] = new
            changed = True
        candidates.append(" ".join(words))
    if changed:
        if candidates:
            tag[attr] = ", ".join(candidates)
        else:
            del tag[attr]


def _process_meta_refresh(soup, base_url, handler, local_dir=None):
    for meta in soup.find_all("meta"):
        if (meta.get("http-equiv") or "").strip().lower() != "refresh":
            continue
        content = meta.get("content") or ""
        match = _REFRESH_URL.match(content)
        if not match:
            continue
        target = match.group(1).strip().strip("'\"")
        new = _apply(handler, base_url, target, "nav", local_dir)
        if new is NEUTRALIZE:
            del meta["content"]
        elif new is not None:
            meta["content"] = content[:match.start(1)] + new


def process_css(css, base_url, handler, local_dir=None):
    """Заменяет адреса в url(...) и @import таблицы стилей (или атрибута style)."""

    def sub_url(match):
        value = next((g for g in match.groups() if g is not None), "")
        new = _apply(handler, base_url, value, "embed", local_dir)
        if new is None:
            return match.group(0)
        if new is NEUTRALIZE:
            new = PLACEHOLDER_IMAGE
        return 'url("%s")' % new.replace('"', "%22")

    def sub_import(match):
        new = _apply(handler, base_url, match.group(2), "res", local_dir)
        if new is None:
            return match.group(0)
        if new is NEUTRALIZE:
            new = PLACEHOLDER_IMAGE
        return '@import "%s"' % new.replace('"', "%22")

    return _CSS_IMPORT.sub(sub_import, _CSS_URL.sub(sub_url, css))


def _process_script(text, base_url, handler, local_dir=None):
    """Заменяет в тексте скрипта полные адреса, ведущие на сохранённые файлы, путями к ним.

    Скрипт часто собирает ссылку или картинку сам, например:
        crumbs = '<a href="https://site.example/main.html#Menu">Главная</a>';
    Такой адрес иначе остаётся адресом сайта. Остальные адреса в скрипте не меняются:
    новый файл из скрипта не запрашивается."""

    def sub(match):
        found = match.group(0)
        url = found.rstrip(_URL_TAIL)
        for close, open_ in (")", "("), ("]", "["), ("}", "{"):    # незакрытая скобка — часть выражения
            while url.endswith(close) and url.count(close) > url.count(open_):
                url = url[:-1]
        new = _apply(handler, base_url, url, "script", local_dir)
        if new is None:
            return found
        if new is NEUTRALIZE:                         # картинка, которую не сохраняют, — прозрачная точка
            new = PLACEHOLDER_IMAGE
        return new + found[len(url):]                 # знаки после адреса остаются частью кода

    return _SCRIPT_URL.sub(sub, text)


def _fix_charset(soup):
    """Приводит объявление кодировки к utf-8: файлы копии сохраняются в utf-8."""
    found = False
    for meta in soup.find_all("meta"):
        if meta.get("charset") is not None:
            meta["charset"] = "utf-8"
            found = True
        if (meta.get("http-equiv") or "").strip().lower() == "content-type" and meta.get("content"):
            content, replaced = _CHARSET_IN_CONTENT.subn(r"\1utf-8", meta["content"], count=1)
            meta["content"] = content if replaced else meta["content"] + "; charset=utf-8"
            found = True
    if not found:
        meta = soup.new_tag("meta")
        meta["charset"] = "utf-8"
        head = soup.find("head")
        if head is not None:
            head.insert(0, meta)
        elif soup.html is not None:
            soup.html.insert(0, meta)
        else:
            soup.insert(0, meta)
    for item in list(soup.contents):
        if isinstance(item, XMLProcessingInstruction):
            fixed = _XML_ENCODING.sub(r"\1utf-8\2", str(item))
            if fixed != str(item):
                item.replace_with(XMLProcessingInstruction(fixed))


def process_html(text, page_url, handler, fix_charset=False, local_dir=None):
    """Вызывает обработчик для всех ссылок страницы и возвращает новый текст страницы.

    Ссылки считаются от адреса страницы с учётом тега <base>; сам <base> из копии удаляется.
    local_dir — папка, в которой лежит сохранённый файл: относительные ссылки на существующие
    в ней файлы считаются уже переписанными и не меняются.
    """
    soup = BeautifulSoup(_protect_ampersands(text), "html.parser")
    base_url = page_url
    for tag in soup.find_all("base", href=True):
        base_url = urljoin(page_url, tag["href"].strip())
        tag.decompose()

    for tag_name, attrs in TAG_ATTRS.items():
        for tag in soup.find_all(tag_name):
            for attr, kind in attrs.items():
                if attr == "srcset":
                    _process_srcset(tag, attr, base_url, handler, _kind_for(tag, attr, kind), local_dir)
                    continue
                value = tag.get(attr)
                if value is None:
                    continue
                kind = _kind_for(tag, attr, kind)
                new = _apply(handler, base_url, value, kind, local_dir)
                if new is NEUTRALIZE:
                    if kind == "image" and attr == "src":
                        tag[attr] = PLACEHOLDER_IMAGE   # картинка заменяется прозрачной точкой
                    else:
                        del tag[attr]
                elif new is not None:
                    tag[attr] = new

    _process_meta_refresh(soup, base_url, handler, local_dir)

    for tag in soup.find_all(style=True):
        tag["style"] = process_css(tag["style"], base_url, handler, local_dir)
    for tag in soup.find_all("style"):
        css = "".join(str(item) for item in tag.contents)
        tag.clear()
        tag.append(process_css(css, base_url, handler, local_dir))
    for tag in soup.find_all("script"):               # адреса внутри скрипта страницы
        if tag.get("src") is not None:
            continue
        script = "".join(str(item) for item in tag.contents)
        rewritten = _process_script(script, base_url, handler, local_dir)
        if rewritten != script:
            tag.clear()
            tag.append(rewritten)

    if fix_charset:
        _fix_charset(soup)
    return str(soup)
