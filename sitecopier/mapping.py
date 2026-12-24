"""Соответствие «адрес в интернете → файл в папке копии».

Структура папок повторяет структуру сайта, а параметры адреса входят в имя файла:
    /news.php                        -> news.html
    /topics.php?issue=25        -> topics_issue_25.html
    /text.php?article_id=3&section=1 -> text_article_id_3_section_1.html
"""
import hashlib
import re
from urllib.parse import unquote, urlsplit

from .categories import MIME_EXTS

MAX_STEM = 100
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_QUERY_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}


def _safe_segment(text):
    """Часть имени, безопасная для Windows, Linux и macOS."""
    text = _BAD_CHARS.sub("_", text).rstrip(" .")
    return text or "_"


def _split_ext(name):
    index = name.rfind(".")
    if index <= 0:
        return name, ""
    return name[:index], name[index + 1:].lower()


def host_folder(url):
    """Имя папки для файлов другого домена (по имени этого домена)."""
    host = urlsplit(url).netloc.rsplit("@", 1)[-1].rsplit(":", 1)[0].lower() or "other-site"
    return _safe_segment(host)


class LocalMapper:
    """Выдаёт уникальные локальные пути для адресов.

    reserved — имена папок корня копии, которые программа оставляет себе (например, для
    страниц-заглушек): файлы сайта с такими первыми частями пути получают к имени добавку."""

    def __init__(self, reserved=()):
        self._files = set()   # нижний регистр уже занятых файлов
        self._dirs = set()    # нижний регистр уже занятых папок
        self._reserved = {name.lower() for name in reserved}

    def allocate(self, url, is_html, mime="", php_as_html=True, prefix=None):
        """Локальный путь (через «/») для адреса. mime — тип полученного файла,
        prefix — папка, в которую кладутся файлы с чужих доменов."""
        parts = urlsplit(url)
        raw = unquote(parts.path)
        folders = [_safe_segment(s) for s in raw.split("/")[:-1] if s not in ("", ".")]
        if prefix:
            folders.insert(0, prefix)
        last = raw.rsplit("/", 1)[-1]
        name = _safe_segment(last) if last else ""
        stem, ext = _split_ext(name)
        if not name:
            stem = "index"                       # адрес папки: /files/ -> files/index.html
        if is_html:
            if php_as_html:
                ext = "html"                     # .php и другие -> .html
        else:
            mime_exts = MIME_EXTS.get(mime.split(";")[0].strip().lower())
            if mime_exts and ext not in mime_exts:
                ext = mime_exts[0]               # download.php?id=7 + application/zip -> .zip
        query = _QUERY_CHARS.sub("_", parts.query).strip("_")
        if query:
            stem = (stem + "_" + query) if stem else query
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
        if len(stem) > MAX_STEM:
            stem = stem[:60].rstrip("_") + "_" + digest
        if stem.lower() in _RESERVED:
            stem = "_" + stem
        if folders and folders[0].lower() in self._reserved:
            folders[0] = folders[0] + "_" + digest   # имя папки оставлено программе

        base_stem = stem
        for _ in range(8):
            rel = "/".join(folders + [stem + ("." + ext if ext else "")])
            low = rel.lower()
            if not self._conflicts(low):
                break
            stem = base_stem + "_" + digest      # разные адреса дали одинаковое имя
        self._files.add(low)
        pieces = low.split("/")
        for i in range(1, len(pieces)):
            self._dirs.add("/".join(pieces[:i]))
        return rel

    def _conflicts(self, low):
        pieces = low.split("/")
        for i in range(1, len(pieces)):
            if "/".join(pieces[:i]) in self._files:     # папка не может называться как файл
                return True
            if "/".join(pieces[:i]) in self._reserved:   # это имя оставлено программе
                return True
        return low in self._files or low in self._dirs or low in self._reserved


def stub_name(url):
    """Путь страницы-заглушки для адреса (без папки заглушек): путь сайта с добавленным .html.

        /songs/924.mp3        -> songs/924.mp3.html
        /topic.php?issue=25   -> topic.php_issue_25.html
    """
    parts = urlsplit(url)
    raw = unquote(parts.path)
    folders = [_safe_segment(s) for s in raw.split("/")[:-1] if s not in ("", ".")]
    last = raw.rsplit("/", 1)[-1]
    stem = _safe_segment(last) if last else "index"
    query = _QUERY_CHARS.sub("_", parts.query).strip("_")
    if query:
        stem += "_" + query
    if len(stem) > MAX_STEM:
        stem = stem[:60].rstrip("_") + "_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
    if stem.lower() in _RESERVED:
        stem = "_" + stem
    return "/".join(folders + [stem + ".html"])
