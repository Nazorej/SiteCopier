"""Проверка логики копирования на имитации сайта (без сети и без Qt).

Запуск:  python tests/test_crawler.py
"""
import atexit
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sitecopier import categories as cats  # noqa: E402
from sitecopier import crawler as crawler_module  # noqa: E402
from sitecopier.crawler import Crawler, FetchResult, Options  # noqa: E402
from sitecopier.htmltools import PLACEHOLDER_IMAGE, process_html  # noqa: E402
from sitecopier.mapping import LocalMapper, stub_name  # noqa: E402
from sitecopier.urls import canonical, clean_input_url, host_of  # noqa: E402

SITE = "https://example.org"

_FOLDERS = []          # временные папки тестов — удаляются в конце работы


def temp_folder():
    folder = tempfile.mkdtemp(prefix="sitecopier-test-")
    _FOLDERS.append(folder)
    return folder


atexit.register(lambda: [shutil.rmtree(folder, ignore_errors=True) for folder in _FOLDERS])

HEAD = ('<meta http-equiv="Content-Type" content="text/html; charset=windows-1251">'
        '<link rel="stylesheet" href="/style.css">')

ARCHIVE = """<!DOCTYPE html>
<html><head><title>Архив</title><base href="https://example.org/">""" + HEAD + """</head>
<body>
<p><a href="topics.php?issue=25#Menu">Тема 25</a></p>
<p><a href="/old.php">Старый адрес</a> <a href="/missing.php">Нет такой</a></p>
<p><a href="https://other.example.net/page.php">Другой сайт</a> <a href="mailto:mail@example.org">Почта</a>
<a href="javascript:void(0)">Пусто</a> <a href="#top">Вверх</a></p>
<p><a href="text.php?issue=3&PHPSESSID=abc">Статья</a></p>
<p><a href="download.php?id=7">Скачать</a> <a href="docs/text.pdf">Документ</a></p>
<p><a href="audio/song.mp3">Песня</a> <a href="works/tom2.htm?p=106">Том 2, часть 106</a>
<a href="works/tom2.htm">Том 2</a></p>
<p><a href="page.php?a=1&b=2">Один</a> <a href="page.php?a=1_b=2">Два</a></p>
<p><a href="dir">Папка</a> <a href="blocked.php">Закрыто</a></p>
<img src="images/logo.png" srcset="images/logo.png 1x, images/logo@2x.png 2x" alt="Логотип">
<audio src="audio/song.mp3" controls></audio>
<video src="video/clip.mp4" poster="images/poster.jpg"></video>
<div style="background:url(images/bg.png)">Фон</div>
<script src="https://cdn.example.net/lib.js"></script>
<img src="\\&quot;images/logo.png\\&quot;" alt="Значок">
<img src=\"images/logo.png\" alt="Равно">
<script language="Javascript"><!--
crumbs = '<a href="https://example.org/topic.php?issue=25&section=1#Menu">Тема</a>&nbsp;&gt;&nbsp;<a href="https://example.org/missing.php">Нет такой</a>';
if (a && b) { photo = "https://example.org/images/logo.png"; }
show( "https://example.org/images/bg.png" );
mark = "https://example.org/topic.php?issue=25&section=1.";
go("https://example.org/scripted.php", "https://example.org/" + id);
var song = "https://example.org/audio/song.mp3";
--></script>
</body></html>"""

TOPICS = """<html><head><title>Тема</title></head><body>
<a href="topic.php?issue=25&section=1">Тема 1</a>
<a href="/article.php?article_id=3262&section=1&issue=">Статья 3262</a>
</body></html>"""

# страница вида .htm с номером части в параметре адреса — как собрания сочинений по частям
TOM2 = """<html><head><title>Том 2</title></head><body>
<a href="tom2.htm?p=93">Часть 93</a> <a href="tom2.htm">Начало</a> <a href="/news.php">Архив</a>
</body></html>"""

ARTICLE = "<html><head><title>Статья</title></head><body><p>Текст статьи</p></body></html>"
NO_CHARSET = "<html><head><title>Без кодировки</title></head><body>Привет</body></html>"

FILES = {
    "/style.css": ("text/css", b"body { background: url(images/bg.png); }\n@import \"print.css\";"),
    "/print.css": ("text/css", b"p { margin: 0 }"),
    "/images/logo.png": ("image/png", b"\x89PNG logo"),
    "/images/logo@2x.png": ("image/png", b"\x89PNG logo2"),
    "/images/poster.jpg": ("image/jpeg", b"\xff\xd8poster"),
    "/images/bg.png": ("image/png", b"\x89PNG bg"),
    "/audio/song.mp3": ("audio/mpeg", b"ID3song"),
    "/video/clip.mp4": ("video/mp4", b"mp4clip"),
    "/docs/text.pdf": ("application/pdf", b"%PDF-1.4 doc"),
}


def fake_fetch(url, kind, cancel_event):
    """Отдаёт страницы и файлы сайта-имитации так, как это делал бы встроенный браузер."""
    parts = urlsplit(url)
    path = parts.path
    if url.startswith(SITE + "/old.php"):
        return FetchResult(ok=True, final_url=SITE + "/new.php", mime="text/html", html=ARTICLE)
    if url == SITE + "/dir":
        return FetchResult(ok=True, final_url=SITE + "/dir/", mime="text/html", html=ARTICLE)
    if url == SITE + "/missing.php":
        return FetchResult(ok=False, status=404, error="HTTP 404")
    if url == SITE + "/blocked.php":
        return FetchResult(ok=False, status=403, blocked=True, error="HTTP 403")
    if url.startswith(SITE + "/download.php"):
        return FetchResult(ok=True, mime="application/zip", data=b"PK zip")
    if url == "https://cdn.example.net/lib.js":
        return FetchResult(ok=True, mime="application/javascript", data=b"window.ok = true;")
    if url.startswith("https://other.example.net/"):
        return FetchResult(ok=True, mime="text/html", html="<html><body>Другой сайт</body></html>")
    if path in FILES:
        mime, data = FILES[path]
        return FetchResult(ok=True, mime=mime, data=data)
    if path == "/news.php":
        return FetchResult(ok=True, mime="text/html", html=ARCHIVE)
    if path == "/topics.php":
        return FetchResult(ok=True, mime="text/html", html=TOPICS)
    if path == "/nocolour.php":
        return FetchResult(ok=True, mime="text/html", html=NO_CHARSET)
    if path == "/works/tom2.htm":
        return FetchResult(ok=True, mime="text/html", html=TOM2)
    if path in ("/topic.php", "/article.php", "/text.php", "/new.php",
                "/page.php"):
        return FetchResult(ok=True, mime="text/html", html=ARTICLE)
    return FetchResult(ok=False, status=404, error="HTTP 404")


class ScriptMessages:
    """Ошибки скриптов, собранные «браузером»: как в движке, подсчёт очищается перед копированием."""

    def __init__(self, items):
        self.items = items
        self.cleared = 0

    def clear(self):
        self.cleared += 1

    def snapshot(self):
        return self.items


def copy_site(**overrides):
    """Копирует сайт-имитацию во временную папку и возвращает (папку, итоги, журнал).

    По умолчанию адреса загружаются по одному: так порядок журнала предсказуем.
    Многопоточность проверяется отдельно (MultiThreadingTest)."""
    overrides.setdefault("threads", 1)
    fetch = overrides.pop("fetch", fake_fetch)
    script_errors = overrides.pop("script_errors", None)
    folder = temp_folder()
    options = Options(start_urls=[overrides.pop("start", SITE + "/news.php#Menu")], out_dir=folder,
                      delay=0, **overrides)
    log = []
    summary = Crawler(options, fetch, log=lambda level, text: log.append((level, text)),
                      script_errors=script_errors).run()
    return folder, summary, log


def read(folder, name):
    with open(os.path.join(folder, *name.split("/")), encoding="utf-8") as handle:
        return handle.read()


REPORT_FILES = ("journal.txt", "errors.txt")     # файлы отчёта программы, а не сайта


def names(folder):
    """Отсортированный список файлов копии (пути через «/») без файлов отчёта программы."""
    found = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/") not in REPORT_FILES:
                found.append(os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/"))
    return sorted(found)


class UrlsTest(unittest.TestCase):
    def test_port_and_ipv6_are_kept(self):
        self.assertEqual(canonical("http://127.0.0.1:8000/news.php#Menu"), "http://127.0.0.1:8000/news.php")
        self.assertEqual(canonical("http://[::1]:8000/x.php?b=2&a=1"), "http://[::1]:8000/x.php?a=1&b=2")
        self.assertEqual(canonical("http://example.org:80/page.php"), "http://example.org/page.php")
        self.assertEqual(host_of("http://127.0.0.1:8000/"), "127.0.0.1")
        self.assertEqual(host_of("http://www.example.org/"), "example.org")

    def test_user_input_is_checked(self):
        self.assertEqual(clean_input_url("example.org/news.php#Menu"), "https://example.org/news.php#Menu")
        self.assertEqual(clean_input_url("  http://127.0.0.1:8000/x.php  "), "http://127.0.0.1:8000/x.php")
        self.assertEqual(clean_input_url("пример.рф"), "https://пример.рф")
        self.assertEqual(clean_input_url("http://[::1]:8000/page.php"), "http://[::1]:8000/page.php")
        for text in ("это не адрес", "example.org второе слово", "ftp://example.org/", "", "   ", "http:///page"):
            self.assertEqual(clean_input_url(text), "", text)


class FullCopyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder, cls.summary, _log = copy_site()

    def test_pages_are_saved_as_html(self):
        self.assertEqual(names(self.folder), [
            "_not-saved/blocked.php.html", "_not-saved/missing.php.html",   # страницы-заглушки
            "article_article_id_3262_issue_section_1.html", "audio/song.mp3",
            "cdn.example.net/lib.js", "dir/index.html", "docs/text.pdf", "download_id_7.zip",
            "images/bg.png", "images/logo.png", "images/logo@2x.png", "images/poster.jpg",
            "new.html", "news.html", "page_a_1_b_2.html", "page_a_1_b_3D2.html",
            "print.css", "style.css", "text_issue_3.html",
            "topic_issue_25_section_1.html", "topics_issue_25.html",
            "video/clip.mp4", "works/tom2.html", "works/tom2_p_106.html", "works/tom2_p_93.html",
        ])

    def test_pages_with_a_number_in_the_address_get_their_own_files(self):
        """Страницы вида tom2.htm?p=106: у каждой части свой файл, ссылки ведут в них."""
        page = read(self.folder, "news.html")
        self.assertIn('href="works/tom2_p_106.html"', page)   # адрес с параметром — свой файл
        self.assertIn('href="works/tom2.html"', page)        # адрес без параметра — другой файл
        part = read(self.folder, "works/tom2_p_106.html")
        self.assertIn('href="tom2_p_93.html"', part)           # относительная ссылка на другую часть
        self.assertIn('href="tom2.html"', part)
        self.assertIn('href="../news.html"', part)
        self.assertIn("<title>Том 2</title>", read(self.folder, "works/tom2_p_93.html"))

    def test_addresses_inside_scripts_lead_to_local_files(self):
        """Полные адреса в скрипте страницы, ведущие на сохранённые файлы, становятся путями к ним."""
        page = read(self.folder, "news.html")
        start = page.index("<script language=")
        script = page[start:page.index("</script>", start)]
        self.assertIn('href="topic_issue_25_section_1.html#Menu"', script)   # страница
        self.assertIn('photo = "images/logo.png"', script)                   # картинка
        self.assertIn('show( "images/bg.png" )', script)                     # скобки вокруг — не часть адреса
        self.assertIn('"topic_issue_25_section_1.html."', script)            # точка после — не часть адреса
        self.assertIn('var song = "audio/song.mp3"', script)
        self.assertIn('href="https://example.org/missing.php"', script)      # не удалось загрузить — адрес сайта
        self.assertIn('go("https://example.org/scripted.php", "https://example.org/" + id)', script)
        self.assertIn("if (a && b)", script)                                 # текст скрипта не испорчен
        self.assertIn("&nbsp;&gt;&nbsp;", script)
        _folder, _summary, log = copy_site()
        self.assertFalse([text for level, text in log if "scripted.php" in text],
                         "по адресам из скрипта не переходят: страница из скрипта не запрашивалась")

    def test_address_with_escaped_quotes_is_understood(self):
        """Адрес вида \\"images/logo.png\\" — опечатка в странице сайта: берётся адрес между кавычками."""
        page = read(self.folder, "news.html")
        self.assertIn('alt="Значок" src="images/logo.png"', page)         # как её записал браузер
        self.assertIn('alt="Равно" src="images/logo.png"', page)          # как в исходном тексте страницы
        self.assertNotIn('\\"', page)
        self.assertNotIn("&quot;images", page)
        _folder, summary, log = copy_site()
        self.assertEqual(summary["failed"], 2)                              # только missing.php и blocked.php
        self.assertFalse([text for level, text in log if "\\" in text])

    def test_php_links_lead_to_saved_html_files(self):
        """В копии не остаётся ссылок на страницы .php, кроме несуществующих и чужих."""
        left = set()
        for name in names(self.folder):
            if name.endswith(".html"):
                left.update(url for url in re.findall(r'(?:href|src)="([^"]*\.php[^"]*)"', read(self.folder, name))
                            if url.startswith("http"))              # путь к заглушке содержит .php, но это файл копии
        self.assertEqual(left, {"https://example.org/missing.php",          # такой страницы нет на сайте
                                "https://example.org/blocked.php",         # сайт закрыл к ней доступ
                                "https://other.example.net/page.php"})     # страница другого сайта

    def test_links_point_to_local_files(self):
        page = read(self.folder, "news.html")
        self.assertIn('href="topics_issue_25.html#Menu"', page)      # .php -> .html, якорь сохранён
        self.assertIn('href="new.html"', page)                              # переход сервера
        self.assertIn('href="text_issue_3.html"', page)          # PHPSESSID не учитывается
        self.assertIn('href="download_id_7.zip"', page)                     # тип узнали после загрузки
        self.assertIn('href="dir/index.html"', page)
        self.assertIn('href="style.css"', page)
        self.assertIn('rel="stylesheet"', page)
        self.assertIn('src="cdn.example.net/lib.js"', page)
        self.assertIn('src="images/logo.png"', page)
        self.assertIn('srcset="images/logo.png 1x, images/logo%402x.png 2x"', page)
        self.assertIn('poster="images/poster.jpg"', page)
        self.assertIn('src="audio/song.mp3"', page)
        self.assertIn('background:url("images/bg.png")', page)
        self.assertNotIn("<base", page)

    def test_links_to_other_sites_stay_online(self):
        page = read(self.folder, "news.html")
        self.assertIn('href="_not-saved/missing.php.html"', page)   # несохранённая страница — заглушка
        self.assertIn('href="https://other.example.net/page.php"', page)
        self.assertIn('href="mailto:mail@example.org"', page)
        self.assertIn('href="javascript:void(0)"', page)
        self.assertIn('href="#top"', page)

    def test_links_from_nested_page_are_relative(self):
        page = read(self.folder, "topics_issue_25.html")
        self.assertIn('href="topic_issue_25_section_1.html"', page)
        self.assertIn("<title>Статья</title>", read(self.folder, "dir/index.html"))

    def test_charset_is_converted_to_utf8(self):
        page = read(self.folder, "news.html")
        self.assertIn('content="text/html; charset=utf-8"', page)
        self.assertTrue(page.startswith("<!DOCTYPE html>"))

    def test_stylesheet_links_are_local(self):
        self.assertEqual(read(self.folder, "style.css"),
                         'body { background: url("images/bg.png"); }\n@import "print.css";')


class SkipFilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder, cls.summary, _log = copy_site(skip=frozenset({"image", "audio", "video", "document", "archive"}))

    def test_skipped_files_are_not_saved(self):
        saved = names(self.folder)
        for name in ("images/logo.png", "audio/song.mp3", "video/clip.mp4", "docs/text.pdf",
                     "download_id_7.zip"):
            self.assertNotIn(name, saved)
        self.assertEqual(self.summary["skipped"], 8)

    def test_embedded_files_are_removed_from_page(self):
        page = read(self.folder, "news.html")
        self.assertIn('src="%s"' % PLACEHOLDER_IMAGE, page)          # картинка — прозрачная точка
        self.assertNotIn("srcset=", page)                            # набор картинок убран
        self.assertRegex(page, r"<audio[^>]*></audio>")               # звук убран
        self.assertRegex(page, r"<video[^>]*></video>")               # видео и заставка убраны
        self.assertIn('url("%s")' % PLACEHOLDER_IMAGE, page)         # фон заменён прозрачной точкой
        self.assertNotIn("example.org/images", page)                 # из интернета ничего не запрашивается
        self.assertIn('photo = "%s"' % PLACEHOLDER_IMAGE, page)      # картинка в скрипте — тоже точка
        self.assertIn('show( "%s" )' % PLACEHOLDER_IMAGE, page)
        self.assertIn('var song = "https://example.org/audio/song.mp3"', page)   # не картинка: адрес сайта

    def test_links_to_skipped_files_lead_to_stub_pages(self):
        page = read(self.folder, "news.html")
        self.assertIn('href="_not-saved/docs/text.pdf.html"', page)
        self.assertIn('href="_not-saved/download.php_id_7.html"', page)

    def test_stylesheet_keeps_working(self):
        self.assertIn(PLACEHOLDER_IMAGE, read(self.folder, "style.css"))
        self.assertIn('href="style.css"', read(self.folder, "news.html"))

    def test_custom_extensions_are_skipped(self):
        folder, summary, _log = copy_site(skip_ext=frozenset({"css"}))
        self.assertNotIn("style.css", names(folder))
        self.assertIn('href="https://example.org/style.css"', read(folder, "news.html"))   # не ссылка на страницу
        self.assertEqual(summary["skipped"], 1)


class StubTest(unittest.TestCase):
    """Ссылки на адреса, не попавшие в копию, ведут на страницы-заглушки с причиной и адресом в интернете."""

    def test_stub_for_missing_page(self):
        folder, summary, log = copy_site()
        self.assertIn('href="_not-saved/missing.php.html"', read(folder, "news.html"))
        stub = read(folder, "_not-saved/missing.php.html")
        self.assertIn("<h1>Эта ссылка не входит в копию сайта</h1>", stub)
        self.assertIn('<a href="https://example.org/missing.php">https://example.org/missing.php</a>', stub)
        self.assertIn("Причина: не удалось загрузить адрес с сайта: HTTP 404.", stub)
        self.assertIn("запустите копирование заново", stub)
        self.assertIn('href="https://example.org/blocked.php"', read(folder, "_not-saved/blocked.php.html"))
        self.assertEqual(summary["stubs"], 2)                       # две ссылки — на два разных адреса
        self.assertIn("Страниц-заглушек для ссылок на несохранённое: 2", read(folder, "journal.txt"))
        self.assertTrue(any("в папке «_not-saved»" in text for _level, text in log))

    def test_links_to_one_address_share_a_stub(self):
        """Одна заглушка на адрес, каким бы способом на него ни ссылались; якорь ссылки сохранён."""
        folder, summary, _log = copy_site(exclude=("TOPICS",))
        self.assertIn('href="_not-saved/topics.php_issue_25.html#Menu"', read(folder, "news.html"))
        stub = read(folder, "_not-saved/topics.php_issue_25.html")
        self.assertIn('<a href="https://example.org/topics.php?issue=25">', stub)
        self.assertEqual([name for name in names(folder) if "topics" in name],   # одна заглушка на адрес
                         ["_not-saved/topics.php_issue_25.html"])

    def test_stub_from_nested_page(self):
        """Из вложенной папки ссылка на заглушку относительная, как и на страницы копии."""
        folder, _summary, _log = copy_site(depth=1)
        self.assertIn('href="../_not-saved/works/tom2.htm_p_93.html"', read(folder, "works/tom2_p_106.html"))
        stub = read(folder, "_not-saved/works/tom2.htm_p_93.html")
        self.assertIn("глубже, чем разрешено параметром «Глубина переходов»", stub)

    def test_stub_for_excluded_link(self):
        folder, _summary, _log = copy_site(exclude=("TOPICS",))
        stub = read(folder, "_not-saved/topics.php_issue_25.html")
        self.assertIn("ссылка содержит слово из списка «Не переходить по ссылкам, содержащим»", stub)
        self.assertIn("уберите слово из списка", stub)

    def test_stub_for_skipped_category(self):
        """Ссылка на файл категории, которая не сохраняется, ведёт на заглушку рядом с его местом в копии."""
        folder, _summary, _log = copy_site(skip=frozenset({"document", "archive"}))
        self.assertIn('href="_not-saved/docs/text.pdf.html"', read(folder, "news.html"))
        stub = read(folder, "_not-saved/docs/text.pdf.html")
        self.assertIn("категории «Документы»", stub)
        self.assertIn("снимите флажок у этой категории", stub)
        archive = read(folder, "_not-saved/download.php_id_7.html")
        self.assertIn("категории «Архивы»", archive)

    def test_stub_for_page_over_limit(self):
        folder, summary, log = copy_site(max_pages=3)
        stubs = [name for name in names(folder) if name.startswith("_not-saved/")]
        self.assertTrue(stubs)
        over = [name for name in stubs if "«Максимум страниц»" in read(folder, name)]
        self.assertTrue(over, "среди заглушек нет страниц сверх предела")
        self.assertEqual(summary["stubs"], len(stubs))
        self.assertTrue(any("страницы сверх предела ведут на страницы-заглушки" in text for _level, text in log))

    def test_stubs_can_be_switched_off(self):
        folder, summary, _log = copy_site(stubs=False)
        self.assertEqual(summary["stubs"], 0)
        self.assertFalse([name for name in names(folder) if name.startswith("_not-saved/")])
        self.assertIn('href="https://example.org/missing.php"', read(folder, "news.html"))
        self.assertNotIn("Страниц-заглушек", read(folder, "journal.txt"))
        self.assertIn("остались адресами в интернете", read(folder, "errors.txt"))

    def test_links_to_other_sites_and_embedded_files_do_not_get_stubs(self):
        """Другой сайт открывается в интернете, а картинка, которую не сохраняли, заменяется прозрачной точкой."""
        folder, summary, _log = copy_site(skip=frozenset({"image"}))
        page = read(folder, "news.html")
        self.assertIn('href="https://other.example.net/page.php"', page)
        self.assertIn('src="%s"' % PLACEHOLDER_IMAGE, page)
        self.assertNotIn("page.php.html", page)
        self.assertIn("Ссылки на эти адреса в копии ведут на страницы-заглушки", read(folder, "errors.txt"))


class OptionsTest(unittest.TestCase):
    def test_php_names_can_be_kept(self):
        folder, _summary, _log = copy_site(php_as_html=False)
        self.assertIn("news.php", names(folder))
        self.assertIn("topics_issue_25.php", names(folder))

    def test_depth_zero_copies_only_start_pages(self):
        folder, summary, _log = copy_site(depth=0)
        self.assertEqual(summary["pages"], 1)
        self.assertIn('href="_not-saved/topics.php_issue_25.html#Menu"', read(folder, "news.html"))   # глубже заданной
        self.assertIn("style.css", names(folder))                   # файлы страницы всё равно копируются

    def test_page_limit(self):
        """Страниц сверх предела не сохраняют, а в журнале и в итогах говорят, сколько их и что делать."""
        folder, summary, log = copy_site(max_pages=3)
        self.assertEqual(summary["pages"], 3)
        self.assertEqual(summary["max_pages"], 3)
        self.assertGreater(summary["limited"], 0)
        warnings = [text for level, text in log if "Достигнут предел числа страниц (3)" in text]
        self.assertEqual(len(warnings), 1)                        # сообщение выводится один раз
        self.assertIn("увеличьте «Максимум страниц»", warnings[0])
        self.assertIn("Не сохранено страниц сверх предела: %d" % summary["limited"], read(folder, "journal.txt"))

    def test_other_sites(self):
        _folder, summary, _log = copy_site(same_site_pages=False)
        self.assertEqual(summary["pages"], 13)                    # страница другого сайта тоже сохранена
        folder, _summary, _log = copy_site(other_host_files=False)
        self.assertNotIn("cdn.example.net/lib.js", names(folder))
        self.assertIn('src="https://cdn.example.net/lib.js"', read(folder, "news.html"))

    def test_excluded_links(self):
        folder, summary, _log = copy_site(exclude=("TOPICS",))
        self.assertNotIn("topics_issue_25.html", names(folder))
        self.assertEqual(summary["skipped"], 1)
        self.assertIn('href="_not-saved/topics.php_issue_25.html#Menu"',
                      read(folder, "news.html"))

    def test_blocked_page_is_reported(self):
        _folder, summary, log = copy_site()
        self.assertEqual(summary["failed"], 2)                      # 404 и 403
        self.assertTrue(any("доступ ограничен" in text for _level, text in log))

    def test_blocked_page_is_retried_after_manual_check(self):
        calls = []
        folder = temp_folder()
        options = Options(start_urls=[SITE + "/news.php"], out_dir=folder, delay=0)
        summary = Crawler(options, fake_fetch, on_blocked=lambda url: calls.append(url) or False).run()
        self.assertEqual(calls, [SITE + "/blocked.php"])
        self.assertEqual(summary["failed"], 2)

    @staticmethod
    def _blocking_fetch(blocked):
        """Сайт, который отвечает 403 на перечисленные адреса и ведёт себя как имитация на остальных."""
        def fetch(url, kind, cancel_event):
            if url in blocked:
                return FetchResult(ok=False, status=403, blocked=True, error="HTTP 403")
            return fake_fetch(url, kind, cancel_event)
        return fetch

    def test_skipped_blocked_pages_do_not_stop_copy(self):
        blocked = {SITE + "/b%d" % n for n in (1, 2, 3)}
        options = Options(start_urls=[SITE + "/news.php"] + sorted(blocked), out_dir=temp_folder(), delay=0)
        answers = []
        summary = Crawler(options, self._blocking_fetch(blocked),
                          on_blocked=lambda url: answers.append(url) or False).run()
        self.assertEqual(len(answers), 4)                         # каждый закрытый адрес спрошен один раз
        self.assertFalse(summary["stopped"])
        self.assertEqual(summary["failed"], 5)                    # 404 и четыре отказа
        self.assertEqual(summary["queued"], 0)

    def test_copy_stops_when_site_keeps_refusing_after_checks(self):
        blocked = {SITE + "/b%d" % n for n in (1, 2, 3, 4)}
        options = Options(start_urls=sorted(blocked), out_dir=temp_folder(), delay=0, threads=1)
        answers = []
        log = []
        summary = Crawler(options, self._blocking_fetch(blocked), log=lambda level, text: log.append(text),
                          on_blocked=lambda url: answers.append(url) or True).run()
        self.assertEqual(len(answers), 5)                         # по два окна на два адреса и одно на третий
        self.assertEqual(answers[-1], SITE + "/b3")
        self.assertTrue(summary["stopped"])
        self.assertEqual(summary["failed"], 3)                    # четвёртый адрес уже не загружался
        self.assertTrue(any("не пускает программу" in text for text in log))

    def test_no_check_windows_after_the_copy_has_stopped(self):
        """С несколькими потоками окно проверки может успеть открыться для адреса, который уже не нужен,
        но после решения об остановке окон больше нет."""
        blocked = {SITE + "/b%d" % n for n in range(1, 9)}
        options = Options(start_urls=sorted(blocked), out_dir=temp_folder(), delay=0, threads=4)
        answers = []
        summary = Crawler(options, self._blocking_fetch(blocked),
                          on_blocked=lambda url: answers.append(url) or True).run()
        self.assertTrue(summary["stopped"])
        self.assertGreaterEqual(len(answers), 5)
        self.assertLess(len(answers), 2 * 4 + 4, "окна проверки продолжали открываться")

    def test_missing_charset_declaration_is_added(self):
        folder, _summary, _log = copy_site(start=SITE + "/nocolour.php")
        self.assertIn('<meta charset="utf-8"/>', read(folder, "nocolour.html"))

    def test_stop_keeps_partial_copy(self):
        folder = temp_folder()
        options = Options(start_urls=[SITE + "/news.php"], out_dir=folder, delay=0, threads=1)
        crawler = Crawler(options, fake_fetch)
        original = crawler._process

        def stop_after_first(entry):
            original(entry)
            crawler.stop()

        crawler._process = stop_after_first
        summary = crawler.run()
        self.assertTrue(summary["stopped"])
        self.assertEqual(summary["pages"], 1)
        self.assertIn('href="https://example.org/missing.php"', read(folder, "news.html"))


class MapperTest(unittest.TestCase):
    def test_names(self):
        mapper = LocalMapper()
        allocate = mapper.allocate
        self.assertEqual(allocate("https://s.example/", True), "index.html")
        self.assertEqual(allocate("https://s.example/news.php", True), "news.html")
        self.assertEqual(allocate("https://s.example/a/topics.php?issue=25", True),
                         "a/topics_issue_25.html")
        self.assertEqual(allocate("https://s.example/dir/", True), "dir/index.html")
        self.assertEqual(allocate("https://s.example/page.htm", True), "page.html")
        self.assertEqual(allocate("https://s.example/pic.php?id=7", False, "image/png"), "pic_id_7.png")

    def test_collisions_and_unsafe_names(self):
        mapper = LocalMapper()
        first = mapper.allocate("https://s.example/p.php?x=a_b", True)
        second = mapper.allocate("https://s.example/p.php?x=a+b", True)
        self.assertEqual(first, "p_x_a_b.html")
        self.assertRegex(second, r"p_x_a_b_[0-9a-f]{8}\.html")
        self.assertEqual(mapper.allocate("https://s.example/CON.php", True), "_CON.html")
        self.assertEqual(mapper.allocate("https://s.example/Тема 1.php", True), "Тема 1.html")
        long_name = mapper.allocate("https://s.example/" + "a" * 300 + ".php", True)
        self.assertLess(len(long_name), 90)
        self.assertTrue(mapper.allocate("https://s.example/x/y.php", True).startswith("x/"))
        self.assertTrue(mapper.allocate("https://s.example/x", False).startswith("x_"))   # «x» занято папкой

    def test_reserved_folder(self):
        """Папка, имя которой программа оставила себе (для заглушек), у сайта получает добавку к имени."""
        mapper = LocalMapper(reserved=(crawler_module.STUB_DIR,))
        self.assertRegex(mapper.allocate("https://s.example/_not-saved/x.php", True), r"^_not-saved_[0-9a-f]{8}/x\.html$")
        self.assertRegex(mapper.allocate("https://s.example/_NOT-SAVED/y.php", True), r"^_NOT-SAVED_[0-9a-f]{8}/y\.html$")
        self.assertEqual(mapper.allocate("https://s.example/not-saved/z.php", True), "not-saved/z.html")
        self.assertEqual(mapper.allocate("https://s.example/_not-saved.php", True), "_not-saved.html")
        self.assertEqual(LocalMapper().allocate("https://s.example/_not-saved/x.php", True), "_not-saved/x.html")

    def test_stub_names(self):
        """Имя заглушки повторяет путь адреса с добавленным .html; параметры адреса входят в имя."""
        self.assertEqual(stub_name("https://s.example/songs/924.mp3"), "songs/924.mp3.html")
        self.assertEqual(stub_name("https://s.example/topic.php?issue=25"), "topic.php_issue_25.html")
        self.assertEqual(stub_name("https://s.example/dir/"), "dir/index.html")   # адрес папки
        self.assertEqual(stub_name("https://s.example/"), "index.html")
        self.assertEqual(stub_name("https://s.example/Тема 1.php#Menu"), "Тема 1.php.html")
        self.assertLess(len(stub_name("https://s.example/" + "a" * 300 + ".php?x=1")), 100)


class AmpersandTest(unittest.TestCase):
    """«&» внутри тегов разбирается так же, как в браузере, а не как в тексте."""

    def process(self, body):
        found = []
        text = process_html("<html><body>" + body + "</body></html>", "https://example.org/news.php",
                            lambda url, kind: found.append(url))
        return text, found

    def test_parameter_names_are_not_turned_into_symbols(self):
        # «&sect», «&copy», «&not», «&reg» — начала имён символов HTML; после них стоит «=» или буква,
        # поэтому браузер оставляет их в адресе как есть
        text, found = self.process("<a href='topic.php?issue=25&section=1&copy=2&notx=3&reg=4'>Тема</a>")
        self.assertEqual(found, ["https://example.org/topic.php?issue=25&section=1&copy=2&notx=3&reg=4"])
        self.assertIn('href="topic.php?issue=25&amp;section=1&amp;copy=2&amp;notx=3&amp;reg=4"', text)

    def test_symbols_are_still_decoded(self):
        # имя с точкой с запятой и имя, после которого нет «=» и буквы, — символы, как и в браузере
        text, _found = self.process("<a href='a.php' title='&copy 2024, &sect;, &amp; more'>Текст</a>")
        self.assertIn('title="© 2024, §, &amp; more"', text)

    def test_script_and_broken_text_are_untouched(self):
        script = '<script>if (a <b && c > d) x = "&not=1";</script>'
        text, found = self.process("<p>a &sect=1 b</p>" + script + "<p>a < b</p>")
        self.assertIn(script, text)
        self.assertIn("<p>a §=1 b</p>", text)          # в тексте страницы «&sect» — символ и без точки с запятой
        self.assertIn("<p>a &lt; b</p>", text)
        self.assertEqual(found, [])


class ExtensionTableTest(unittest.TestCase):
    """Таблица расширений — наборы слов. Набор отдельных букв не находил ни одного расширения,
    и файлы отмеченных категорий скачивались целиком."""

    def test_extensions_are_found(self):
        self.assertEqual(cats.category_by_extension("mp3"), "audio")
        self.assertEqual(cats.category_by_extension("PDF"), "document")
        self.assertEqual(cats.category_by_extension("png"), "image")
        self.assertEqual(cats.category_by_extension("zip"), "archive")
        self.assertEqual(cats.category_by_extension("mp4"), "video")
        for extension in ("html", "php", "css", "js", ""):       # страницы, стили и скрипты — не категории
            self.assertIsNone(cats.category_by_extension(extension), extension)

    def test_every_extension_is_a_whole_word(self):
        """Бывшая ошибка: frozenset("mp3 wav") — набор букв «m», «p», «3», … вместо слов."""
        for extensions in cats.EXTENSIONS.values():
            self.assertTrue(extensions)
            self.assertEqual(extensions, frozenset(extension for extension in extensions if extension.strip()),
                             sorted(extensions)[:5])
            self.assertGreater(len(extensions), 10, sorted(extensions)[:5])
        self.assertEqual([extension for extensions in cats.EXTENSIONS.values()
                          for extension in extensions if len(extension) < 2], ["z"])   # архив .z


class SkipByExtensionTest(unittest.TestCase):
    def test_files_with_a_skipped_extension_are_never_requested(self):
        """Файл, на который ведёт обычная ссылка, не скачивается, если его категория отмечена."""
        calls = []

        def counting_fetch(url, kind, cancel_event):
            calls.append(url)
            return fake_fetch(url, kind, cancel_event)

        folder, summary, log = copy_site(skip=frozenset({"audio", "document", "archive", "video"}),
                                        fetch=counting_fetch)
        for address in ("/audio/song.mp3", "/docs/text.pdf", "/video/clip.mp4"):
            self.assertNotIn(SITE + address, calls, "файл %s запрашивался у сайта" % address)
        self.assertEqual(calls.count(SITE + "/download.php?id=7"), 1)   # без расширения: тип узнаётся после загрузки
        self.assertNotIn("audio/song.mp3", names(folder))
        self.assertNotIn("docs/text.pdf", names(folder))
        self.assertEqual(summary["skipped_by_reason"]["Аудио"], 1)
        self.assertEqual(summary["skipped_by_reason"]["Документы"], 1)
        self.assertTrue(any("Пропущено (Аудио): /audio/song.mp3" in text for _level, text in log))

    def test_file_without_extension_of_a_skipped_type_is_skipped_after_loading(self):
        calls = []
        folder, summary, _log = copy_site(skip=frozenset({"archive"}),
                                          fetch=lambda url, kind, event: (calls.append(url) or fake_fetch(url, kind, event)))
        self.assertEqual(calls.count(SITE + "/download.php?id=7"), 1)
        self.assertNotIn("download_id_7.zip", names(folder))
        self.assertEqual(summary["skipped_by_reason"]["Архивы"], 1)


class ProgressiveRewriteTest(unittest.TestCase):
    """Ссылки переписываются по ходу копирования: копию можно открывать до его окончания."""

    def test_links_to_files_saved_earlier_are_local_at_once(self):
        folder = temp_folder()
        options = Options(start_urls=[SITE + "/news.php"], out_dir=folder, delay=0, threads=1)
        crawler = Crawler(options, fake_fetch)
        snapshots = {}
        original = crawler._process

        def process(entry):
            original(entry)
            if entry.is_html and entry.local:
                snapshots[entry.local] = read(folder, entry.local)

        crawler._process = process
        crawler.run()
        # страницы в папке сохранены позже главной: ссылки на неё уже локальные
        for name in ("works/tom2_p_106.html", "works/tom2.html",
                     "works/tom2_p_93.html"):
            self.assertIn('href="../news.html"', snapshots[name], name)
        # «Том 2» без номера сохранены позже страницы со ссылкой на них: ссылка пока полная
        self.assertIn('href="https://example.org/works/tom2.htm"', snapshots["works/tom2_p_106.html"])
        # а страница, сохранённая позже них, сразу получает локальную ссылку
        self.assertIn('href="tom2.html"', snapshots["works/tom2_p_93.html"])
        # статью сохраняет позже страницы со ссылкой: ссылка пока полная, её допишет конец копирования
        self.assertIn('href="https://example.org/article.php?article_id=3262&amp;section=1&amp;issue="',
                      snapshots["topics_issue_25.html"])
        self.assertIn('href="tom2.html"', read(folder, "works/tom2_p_106.html"))
        self.assertIn('href="article_article_id_3262_issue_section_1.html"',
                      read(folder, "topics_issue_25.html"))

    def test_start_pages_are_refreshed_during_copying(self):
        folder = temp_folder()
        options = Options(start_urls=[SITE + "/news.php"], out_dir=folder, delay=0, threads=1)
        crawler = Crawler(options, fake_fetch)
        seen = {}
        original = crawler._rewrite_links

        def rewrite():
            seen["news"] = read(folder, "news.html")          # главная страница до последнего переписывания
            original()

        crawler._rewrite_links = rewrite
        with mock.patch.object(crawler_module, "REFRESH_EVERY", 5):
            crawler.run()
        self.assertIn('href="topics_issue_25.html#Menu"', seen["news"])     # сохранена среди первых пяти
        self.assertIn('href="new.html"', seen["news"])
        self.assertIn('href="topics_issue_25.html#Menu"', read(folder, "news.html"))   # и осталась такой

    def test_rewriting_twice_keeps_links(self):
        """Повторное переписывание не превращает локальные ссылки обратно в адреса сайта."""
        folder, _summary, _log = copy_site()
        asked = []

        def handler(url, kind):
            asked.append(url)
            return "https://changed.example/"

        def rewrite_again(name, base, is_css=False):
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            if is_css:
                return crawler_module.process_css(text, base, handler, os.path.dirname(path))
            return crawler_module.process_html(text, base, handler, local_dir=os.path.dirname(path))

        asked.clear()
        self.assertNotIn("changed.example", rewrite_again("topics_issue_25.html", SITE + "/topics.php?issue=25"))
        self.assertEqual(asked, [], "локальные ссылки снова отданы обработчику")
        self.assertNotIn("changed.example", rewrite_again("style.css", SITE + "/style.css", is_css=True))
        # в главной странице обработчику достались только те ссылки, что остались адресами в интернете:
        # другой сайт — в ссылке (1) и в скрипте страницы (ещё 3); missing.php и blocked.php — заглушки
        news = rewrite_again("news.html", SITE + "/news.php")
        self.assertEqual(news.count("changed.example"), 4)
        self.assertIn('href="topics_issue_25.html#Menu"', news)
        self.assertIn('src="images/logo.png"', news)


class MultiThreadingTest(unittest.TestCase):
    def test_several_threads_give_the_same_copy(self):
        single, summary_one, _log = copy_site()
        threaded, summary_many, _log = copy_site(threads=4)
        self.assertEqual(names(threaded), names(single))
        for name in names(single):
            if name.endswith((".html", ".css")):
                self.assertEqual(read(threaded, name), read(single, name), name)
        for key in ("pages", "files", "skipped", "failed", "bytes"):
            self.assertEqual(summary_many[key], summary_one[key], key)
        self.assertEqual(summary_many["queued"], 0)
        self.assertEqual(summary_many["entry_page"], "news.html")

    def test_volume_is_the_size_of_the_copy(self):
        """Объём считается по файлам после переписывания ссылок, а не по моменту сохранения:
        тогда он не зависит от того, в каком порядке потоки сохранили страницы."""
        for threads in (1, 4):
            folder, summary, _log = copy_site(threads=threads)
            total = sum(os.path.getsize(os.path.join(root, name))
                        for root, _dirs, files in os.walk(folder) for name in files if name not in REPORT_FILES)
            self.assertEqual(summary["bytes"], total, threads)

    def test_requests_run_at_the_same_time(self):
        lock = threading.Lock()
        state = {"active": 0, "most": 0}

        def slow_fetch(url, kind, cancel_event):
            with lock:
                state["active"] += 1
                state["most"] = max(state["most"], state["active"])
            try:
                time.sleep(0.03)
                return fake_fetch(url, kind, cancel_event)
            finally:
                with lock:
                    state["active"] -= 1

        starts = [SITE + path for path in ("/news.php", "/topics.php?issue=25", "/new.php", "/nocolour.php",
                                           "/article.php", "/missing.php")]
        options = Options(start_urls=starts, out_dir=temp_folder(), delay=0, depth=0, threads=3)
        summary = Crawler(options, slow_fetch).run()
        self.assertEqual(state["most"], 3, "три потока не работали одновременно")
        self.assertEqual((summary["pages"], summary["failed"]), (5, 1))

    def test_stop_ends_all_threads(self):
        calls = []
        folder = temp_folder()
        options = Options(start_urls=[SITE + "/news.php"], out_dir=folder, delay=0, threads=3)

        def stopping_fetch(url, kind, cancel_event):
            calls.append(url)
            if len(calls) >= 4:
                crawler.stop()
            return fake_fetch(url, kind, cancel_event)

        crawler = Crawler(options, stopping_fetch)
        summary = crawler.run()
        self.assertTrue(summary["stopped"])
        self.assertLess(len(calls), 12, "после «Остановить» запросы продолжались")
        self.assertLessEqual(summary["pages"] + summary["files"] + summary["failed"], 6)

    def test_failure_in_a_thread_stops_the_copy_and_is_raised(self):
        def broken_fetch(url, kind, cancel_event):
            if "topics" in url:
                raise RuntimeError("сбой в потоке")
            return fake_fetch(url, kind, cancel_event)

        options = Options(start_urls=[SITE + "/news.php"], out_dir=temp_folder(), delay=0, threads=3)
        with self.assertRaises(RuntimeError):
            Crawler(options, broken_fetch).run()


class RetryTest(unittest.TestCase):
    def copy_with(self, answer, **patches):
        calls = []

        def fetch(url, kind, cancel_event):
            calls.append(url)
            result = answer(url)
            return result if result is not None else fake_fetch(url, kind, cancel_event)

        options = Options(start_urls=[SITE + "/news.php"], out_dir=temp_folder(), delay=0, threads=1)
        patches.setdefault("REFRESH_EVERY", crawler_module.REFRESH_EVERY)   # менять нечего — заглушка
        with mock.patch.multiple(crawler_module, **patches):
            summary = Crawler(options, fetch).run()
        return summary, calls

    def test_quick_connection_failure_is_repeated_once(self):
        summary, calls = self.copy_with(lambda url: FetchResult(ok=False, status=0, error="сбой связи")
                                        if "topics" in url else None)
        self.assertEqual(calls.count(SITE + "/topics.php?issue=25"), 2)
        self.assertEqual(summary["failed"], 3)                   # сбой связи, 404 и 403

    def test_long_wait_ending_with_an_error_is_not_repeated(self):
        def slow_timeout(url):
            if "topics" not in url:
                return None
            time.sleep(0.05)
            return FetchResult(ok=False, status=0, error="Превышено время ожидания")

        summary, calls = self.copy_with(slow_timeout, FAST_FAILURE_SECONDS=0.01)
        self.assertEqual(calls.count(SITE + "/topics.php?issue=25"), 1, "долгое ожидание повторилось")
        self.assertEqual(summary["failed"], 3)


class ReportTest(unittest.TestCase):
    """Файлы «errors.txt» и «journal.txt» в папке копии — по ним видно, что не загрузилось."""

    def test_errors_file_lists_failed_addresses(self):
        folder, _summary, _log = copy_site()
        text = read(folder, "errors.txt")
        self.assertIn("Сайт: example.org", text)
        self.assertIn("Не удалось загрузить: 2", text)
        self.assertIn("HTTP 404 — 1", text)
        self.assertIn("доступ ограничен (HTTP 403) — 1", text)
        self.assertIn("HTTP 404\n        https://example.org/missing.php", text)
        self.assertIn("доступ ограничен (HTTP 403)\n        https://example.org/blocked.php", text)
        self.assertIn("копирование завершено", text)
        with open(os.path.join(folder, "errors.txt"), "rb") as handle:
            self.assertEqual(handle.read(3), b"\xef\xbb\xbf")    # метка кодировки: «Блокнот» в Windows верно покажет текст

    def test_journal_file_has_the_whole_run(self):
        folder, summary, _log = copy_site()
        journal = read(folder, "journal.txt")
        for line in ("Начало копирования", "Страница: /news.php", "Ошибка [HTTP 404]: /missing.php",
                     "Ссылки в сохранённых файлах переписываются", "Копирование завершено.",
                     "Сохранено страниц: %d" % summary["pages"], "Не удалось загрузить: 2"):
            self.assertIn(line, journal)
        self.assertNotIn("Ошибки копирования", read(folder, "journal.txt").split("\n")[1])

    def test_no_errors_file_without_errors(self):
        folder, summary, _log = copy_site(depth=0)
        self.assertEqual(summary["failed"], 0)
        self.assertFalse(os.path.exists(os.path.join(folder, "errors.txt")))
        self.assertIn("Не удалось загрузить: 0", read(folder, "journal.txt"))

    def test_journal_lists_script_errors_together(self):
        """Ошибки скриптов сайта собираются по тексту: сколько раз, в каком скрипте, на каких страницах."""
        messages = ScriptMessages([
            ("Uncaught ReferenceError: crumbs is not defined", 212, "https://example.org/menu.js",
             ["https://example.org/a.html", "https://example.org/b.html", "https://example.org/c.html"]),
            ("Uncaught TypeError: openSideMenu is not a function", 1, "https://example.org/x.html",
             ["https://example.org/x.html"]),
        ])
        folder, _summary, _log = copy_site(script_errors=messages)
        self.assertIn("\nОшибки в скриптах самого сайта (на копирование они не влияют):\n"
                      "    Uncaught ReferenceError: crumbs is not defined\n"
                      "        в скрипте https://example.org/menu.js\n"
                      "        на страницах: https://example.org/a.html, https://example.org/b.html\n"
                      "        всего 212 раз\n"
                      "    Uncaught TypeError: openSideMenu is not a function\n"
                      "        на страницах: https://example.org/x.html\n", read(folder, "journal.txt"))
        self.assertEqual(messages.cleared, 1)       # подсчёт ошибок начинается заново с каждой копией

    def test_times_are_written_in_the_right_form(self):
        from sitecopier.report import _times
        self.assertEqual([_times(count) for count in (1, 2, 5, 11, 21, 22, 25, 100, 111, 121, 124)],
                         ["1 раз", "2 раза", "5 раз", "11 раз", "21 раз", "22 раза", "25 раз",
                          "100 раз", "111 раз", "121 раз", "124 раза"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
