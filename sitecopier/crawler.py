"""Обход сайта и сохранение его копии в папку.

Класс Crawler не зависит от Qt: способ загрузки передаётся ему как функция
fetch(адрес, тип, событие_остановки) -> FetchResult. Это позволяет проверять
логику копирования на простой имитации сайта.

Адреса загружают несколько потоков (Options.threads). Общее состояние — список адресов,
очередь и счётчики — защищено блокировкой, а сами загрузки идут без блокировки.
Ссылки в сохранённом файле переписываются сразу — на файлы, сохранённые раньше, — и ещё раз
в конце копирования, когда известны все сохранённые файлы. Поэтому копию можно открывать
и до окончания копирования.
"""
import hashlib
import os
import posixpath
import re
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from html import escape
from urllib.parse import quote

from . import categories as cats
from .htmltools import NEUTRALIZE, process_css, process_html
from .mapping import LocalMapper, host_folder, stub_name
from .report import CopyReport
from .urls import canonical, extension_of, fragment_of, host_of, is_http, short, strip_fragment

# столько сообщений о пропущенных файлах выводится в журнал подряд
SKIP_LOG_LIMIT = 150
# после стольких обработанных адресов ссылки в стартовых страницах переписываются заново
REFRESH_EVERY = 100
# ошибка, наступившая быстрее этих секунд, считается сбоем связи и повторяется один раз;
# долгое ожидание, которое закончилось ошибкой, второй раз не выполняется
FAST_FAILURE_SECONDS = 15
MAX_WORKERS = 16
DEFAULT_MAX_PAGES = 30000            # предел числа страниц, пока пользователь не задал свой
# папка в корне копии со страницами-заглушками; файлы сайта с такой первой папкой получают добавку к имени
STUB_DIR = "_not-saved"
# ссылки на адреса в этих состояниях ведут на страницы-заглушки
_STUB_STATES = ("skipped", "failed", "outside")
_STUB_TITLE = "Эта ссылка не входит в копию сайта"
_CATEGORY_LABELS = frozenset(label for _key, label in cats.CATEGORIES)   # причины «файл категории не сохранён»
_STUB_HTML = ("<!DOCTYPE html>\n<html lang=\"ru\">\n<head>\n<meta charset=\"utf-8\">\n"
              "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
              "<title>%(title)s</title>\n"
              "<style>\nbody{margin:0;padding:24px 6vw;max-width:60em;font-family:system-ui,\"Segoe UI\",Arial,"
              "sans-serif;line-height:1.5;color:#222}\na{overflow-wrap:anywhere}\n</style>\n</head>\n<body>\n"
              "<h1>%(title)s</h1>\n"
              "<p>Адрес в интернете: <a href=\"%(href)s\">%(url)s</a></p>\n"
              "<p>Причина: %(why)s</p>\n%(advice)s</body>\n</html>\n")

_META_CHARSET = re.compile(br"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]+)""", re.I)
_CSS_CHARSET = re.compile(r"""@charset\s+["']([\w.-]+)["']""", re.I)
_HTML_START = re.compile(br"\s*(<!doctype\s+html|<html[\s>])", re.I)
_EMBED_KINDS = ("embed", "image", "audio", "video")


@dataclass
class Options:
    """Параметры копирования."""
    start_urls: list
    out_dir: str
    depth: int = -1                      # -1 — без ограничения
    max_pages: int = DEFAULT_MAX_PAGES
    delay: float = 0.1
    threads: int = 3                     # сколько адресов загружается одновременно
    same_site_pages: bool = True         # страницы только этого сайта
    other_host_files: bool = True        # файлы (стили, скрипты, картинки) с других доменов
    php_as_html: bool = True             # сохранять страницы .php как .html
    skip: frozenset = field(default_factory=frozenset)       # ключи категорий из categories.CATEGORIES
    skip_ext: frozenset = field(default_factory=frozenset)   # дополнительные расширения без точки
    ignore_params: tuple = ("PHPSESSID", "utm_*", "fbclid", "gclid", "yclid")
    exclude: tuple = ()                  # не переходить по ссылкам, содержащим эти строки
    stubs: bool = True                   # страницы-заглушки для ссылок на адреса, не попавшие в копию


@dataclass
class FetchResult:
    """Результат загрузки одного адреса."""
    ok: bool = False
    status: int = 0
    mime: str = ""
    data: bytes = None       # исходное содержимое файла
    html: str = None         # текст HTML-страницы
    final_url: str = ""      # адрес после переходов сервера
    error: str = ""
    blocked: bool = False    # сайт требует проверки или входа


def stub_page(url, reason):
    """Текст страницы-заглушки: адрес в интернете, причина, по которой адрес не вошёл в копию, и подсказка."""
    again = "запустите копирование заново."
    if reason == "исключено":
        why = "ссылка содержит слово из списка «Не переходить по ссылкам, содержащим»."
        advice = "Чтобы сохранить и эту страницу, уберите слово из списка в параметрах и " + again
    elif reason == "свои расширения":
        why = "расширение файла входит в список дополнительных расширений, которые программа не сохраняет."
        advice = "Чтобы сохранить и этот файл, уберите расширение из списка в параметрах и " + again
    elif reason == "глубина":
        why = "страница находится глубже, чем разрешено параметром «Глубина переходов»."
        advice = "Чтобы сохранить и её, увеличьте глубину в параметрах и " + again
    elif reason == "limit":
        why = "достигнут предел числа страниц (параметр «Максимум страниц»)."
        advice = "Чтобы сохранить и её, увеличьте предел в параметрах и " + again
    elif reason in _CATEGORY_LABELS:
        why = ("файл относится к категории «%s», а такие файлы программа не сохраняет "
               "(флажки в группе «Не сохранять файлы»).") % reason
        advice = "Чтобы сохранить и его, снимите флажок у этой категории в параметрах и " + again
    else:
        why = "не удалось загрузить адрес с сайта: %s." % reason
        advice = ("Если этот адрес открывается в браузере, " + again +
                  " Если браузер его тоже не открывает, на сайте ссылка ведёт на несуществующую страницу.")
    return _STUB_HTML % {"title": escape(_STUB_TITLE), "href": escape(url, quote=True), "url": escape(url),
                         "why": escape(why), "advice": "<p>%s</p>\n" % escape(advice)}


class Entry:
    """Адрес, о котором узнала программа."""
    __slots__ = ("url", "kind", "depth", "status", "local", "mime", "is_html", "is_css", "reason")

    def __init__(self, url, kind, depth):
        self.url = url
        self.kind = kind
        self.depth = depth
        self.status = "pending"   # pending / done / skipped / outside / failed / alias
        self.local = None         # путь в папке копии
        self.mime = ""
        self.is_html = False
        self.is_css = False
        self.reason = ""


def decode_bytes(data, mime=""):
    """Раскодирует байты текстового файла: BOM, заголовок, <meta charset>, затем частые кодировки."""
    candidates = []
    if data.startswith(b"\xef\xbb\xbf"):
        candidates.append("utf-8-sig")
    elif data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        candidates.append("utf-16")
    match = re.search(r"charset\s*=\s*\"?([\w.-]+)", mime or "", re.I)
    if match:
        candidates.append(match.group(1))
    meta = _META_CHARSET.search(data[:4096])
    if meta:
        candidates.append(meta.group(1).decode("ascii", "replace"))
    candidates += ["utf-8", "cp1251", "latin-1"]
    seen = set()
    for encoding in candidates:
        if encoding.lower() in seen:
            continue
        seen.add(encoding.lower())
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


class Crawler:
    """Загружает страницы и файлы, на которые они ссылаются, и переписывает ссылки."""

    def __init__(self, options, fetch, log=None, progress=None, on_blocked=None, script_errors=None):
        self.opts = options
        self.fetch = fetch
        self.log = log or (lambda level, message: None)
        self.progress = progress or (lambda stats: None)
        self.on_blocked = on_blocked          # on_blocked(адрес) -> True, если пользователь прошёл проверку
        self.script_errors = script_errors    # ошибки скриптов страниц (объект движка: clear() и snapshot())
        self.out_dir = os.path.abspath(options.out_dir)
        self.mapper = LocalMapper(reserved=(STUB_DIR,))
        self.entries = {}
        self.queue = deque()
        self.site_hosts = {host_of(url) for url in options.start_urls}
        self.stop_event = threading.Event()
        self.stats = {"pages": 0, "files": 0, "skipped": 0, "failed": 0, "queued": 0, "bytes": 0}
        self.skipped_by_reason = Counter()
        self.entry_page = None                # локальный путь первой стартовой страницы
        self.stopped_early = False
        self.limited_pages = 0               # страницы, не сохранённые из-за предела числа страниц
        self._limit_noted = False
        self.stubs = {}                      # адрес → путь страницы-заглушки
        self._stub_names = {}                # путь страницы-заглушки → адрес, которому он отдан
        self._stub_noted = False
        self.report = None                    # файлы «journal.txt» и «errors.txt»; создаётся в run()
        try:
            self.workers = max(1, min(int(options.threads or 1), MAX_WORKERS))
        except (AttributeError, TypeError, ValueError):
            self.workers = 1
        self._lock = threading.RLock()        # защищает entries, queue, stats и имена файлов
        self._idle = threading.Condition(self._lock)
        self._active = 0                      # адреса, которые загружаются прямо сейчас
        self._processed = 0
        self._crash = None                    # первое исключение в потоке копирования
        self._check_lock = threading.Lock()   # окно проверки ждёт по одному потоку
        self._rewrite_lock = threading.Lock()  # стартовые страницы обновляются по одному потоку
        self._requests = 0
        self._blocked_failures = 0
        self._skip_log_left = SKIP_LOG_LIMIT
        self._unlogged_skips = 0
        self._errors_noted = False

    # ------------------------------------------------------------------ управление

    def stop(self):
        """Просит остановить копирование после текущего запроса."""
        self.stop_event.set()

    def note(self, level, message):
        """Записывает сообщение в журнал окна и в файл журнала (для сообщений вне обхода)."""
        self._log(level, message)

    def run(self):
        """Копирует сайт и возвращает итоги."""
        os.makedirs(self.out_dir, exist_ok=True)
        self.report = CopyReport(self.out_dir, host_of(self.opts.start_urls[0]) if self.opts.start_urls else "")
        self.report.stub_links = bool(self.opts.stubs)
        self._forget_script_errors()
        with self._lock:
            for url in self.opts.start_urls:
                self._add(url, "page", 0)
        self._log("info", "Начало копирования. Стартовых адресов: %d, одновременных загрузок: %d." % (
            len(self.opts.start_urls), self.workers))
        self._report()
        try:
            others = [threading.Thread(target=self._worker, name="sitecopier-%d" % number, daemon=True)
                      for number in range(1, self.workers)]
            for thread in others:
                thread.start()
            try:
                self._worker()
            finally:
                for thread in others:
                    thread.join()
            if self._crash is not None:
                raise self._crash
            with self._lock:
                if self._unlogged_skips:
                    self._log("info", "…и ещё пропущено файлов: %d" % self._unlogged_skips)
            self._rewrite_links()
            self._measure_bytes()
            self.entry_page = self._entry_page()
            self._report()
            summary = self.summary()
            self._note_script_errors()
            self.report.finish(summary, stopped=summary["stopped"])
            return summary
        except BaseException:
            self._note_script_errors()
            self.report.finish(crashed=True)     # в журнале видно, что копирование не дошло до конца
            raise

    def _forget_script_errors(self):
        """Ошибки скриптов собирает браузер, общий для всех копий: перед новой копией подсчёт начинается заново."""
        if self.script_errors is None:
            return
        try:
            self.script_errors.clear()
        except Exception:                          # подсчёт сообщений не должен мешать копированию
            pass

    def _note_script_errors(self):
        """Записывает в журнал сообщения скриптов страниц, собранные браузером."""
        if self.script_errors is None or self.report is None:
            return
        try:
            items = self.script_errors.snapshot()
        except Exception:                          # сбор сообщений не должен мешать итогам копирования
            return
        for message, count, source, pages in items:
            self.report.script_error(message, count, source, pages)

    def summary(self):
        with self._lock:
            return dict(self.stats, out_dir=self.out_dir, entry_page=self.entry_page,
                        stopped=self.stop_event.is_set(), skipped_by_reason=dict(self.skipped_by_reason),
                        limited=self.limited_pages, max_pages=self.opts.max_pages,
                        stubs=len(self.stubs), stubs_enabled=bool(self.opts.stubs))

    def _worker(self):
        """Загружает адреса из очереди, пока она не опустеет. Так работает каждый поток копирования."""
        while True:
            refresh = False
            with self._idle:
                while not self.queue and self._active and not self.stop_event.is_set():
                    self._idle.wait(0.5)              # занятые потоки могут добавить адреса
                if self.stop_event.is_set() or not self.queue:
                    return
                entry = self.entries[self.queue.popleft()]
                self.stats["queued"] -= 1
                if entry.status != "pending":
                    continue
                if entry.kind in ("page", "nav") and self.stats["pages"] >= self.opts.max_pages:
                    entry.status, entry.reason = "outside", "limit"
                    self._note_limit()
                    continue
                self._active += 1
            try:
                self._process(entry)
                with self._lock:
                    self._processed += 1
                    refresh = self._processed % REFRESH_EVERY == 0
            except Exception as error:                # остальные потоки заканчивают текущие запросы
                with self._lock:
                    if self._crash is None:
                        self._crash = error
                self.stop_event.set()
            finally:
                with self._idle:
                    self._active -= 1
                    self._idle.notify_all()
            if refresh:
                self._refresh_entry_pages()
            self._report()

    # ------------------------------------------------------------------ новые адреса

    def _add(self, url, kind, depth):
        """Регистрирует найденный адрес; возвращает его состояние."""
        url = strip_fragment(url)
        if not is_http(url):
            return "outside"
        with self._lock:
            key = canonical(url, self.opts.ignore_params)
            if key in self.entries:
                return self.entries[key].status
            entry = Entry(url, kind, depth)
            self.entries[key] = entry
            verdict = self._verdict(url, kind, depth)
            if verdict is None:
                self.queue.append(key)
                self.stats["queued"] += 1
                self._idle.notify_all()
                return "pending"
            entry.status, entry.reason = verdict
            if entry.status == "skipped":
                self._count_skipped(entry.reason)
                if self._skip_log_left > 0:
                    self._skip_log_left -= 1
                    self._log("skip", "Пропущено (%s): %s" % (entry.reason, short(url)))
                else:
                    self._unlogged_skips += 1
            return entry.status

    def _verdict(self, url, kind, depth):
        """Решение по адресу: None — загружать; иначе (состояние, причина)."""
        host = host_of(url)
        if kind == "nav":
            if self.opts.same_site_pages and host not in self.site_hosts:
                return "outside", "другой сайт"
            if self.opts.depth >= 0 and depth > self.opts.depth:
                return "outside", "глубина"
        elif not self.opts.other_host_files and host not in self.site_hosts:
            return "outside", "другой сайт"
        lowered = url.lower()
        if any(part.strip().lower() in lowered for part in self.opts.exclude if part.strip()):
            return "skipped", "исключено"
        extension = extension_of(url)
        if extension in self.opts.skip_ext:
            return "skipped", "свои расширения"
        category = cats.category_by_extension(extension) or cats.KIND_CATEGORY.get(kind)
        if category and category in self.opts.skip:
            return "skipped", cats.category_label(category)
        return None

    # ------------------------------------------------------------------ загрузка

    def _process(self, entry):
        result = self._fetch_with_retries(entry)
        if result is None:
            return
        mime = result.mime
        is_html = result.html is not None or cats.is_html_mime(mime) or bool(
            result.data is not None and not mime.startswith("image/") and _HTML_START.match(result.data))
        category = cats.mime_category(mime)
        if not is_html and category and category in self.opts.skip:
            # тип файла стал известен только после загрузки (например, download.php?id=7 отдал архив)
            with self._lock:
                self._mark_skipped(entry, cats.category_label(category))
            return
        placed = self._place(entry, result, is_html)
        if placed is None:
            return
        path, base_url, local, alias = placed
        if is_html:
            text = result.html if result.html is not None else decode_bytes(result.data, mime)
            payload = process_html(text, base_url, self._save_handler(entry, local), fix_charset=True).encode("utf-8")
        elif cats.is_css_mime(mime):
            text = decode_bytes(result.data, mime)
            text = _CSS_CHARSET.sub('@charset "utf-8"', process_css(text, base_url, self._save_handler(entry, local)),
                                    count=1)
            payload = text.encode("utf-8")
        else:
            payload = result.data or b""
        with self._lock:
            self._save(path, payload)
            self.stats["bytes"] += len(payload)
            entry.status = "done"
            entry.local = local
            entry.mime = mime
            entry.is_html = is_html
            entry.is_css = cats.is_css_mime(mime)
            if alias is not None:
                alias.local = local
            if is_html:
                self.stats["pages"] += 1
                self._log("ok", "Страница: %s" % short(entry.url))
            else:
                self.stats["files"] += 1

    def _place(self, entry, result, is_html):
        """Учитывает переход сервера и выбирает имя файла.

        Возвращает (путь к файлу, адрес для относительных ссылок, путь в папке копии,
        запись-псевдоним старого адреса или None) либо None — файл уже сохранён под другим
        адресом или достигнут предел страниц.
        """
        mime = result.mime
        with self._lock:
            key, alias, base_url = self._apply_redirect(entry, result.final_url)
            if key is None:
                return None
            if is_html and entry.kind not in ("page", "nav") and self.stats["pages"] >= self.opts.max_pages:
                entry.status, entry.reason = "outside", "limit"
                self._note_limit()
                return None
            prefix = None
            if host_of(base_url) not in self.site_hosts:
                prefix = host_folder(base_url)     # файлы с других доменов лежат в своей папке
            local = self.mapper.allocate(key, is_html, mime, self.opts.php_as_html, prefix)
            path = os.path.join(self.out_dir, *local.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            return path, base_url, local, alias

    def _apply_redirect(self, entry, final_url):
        """Учитывает переход сервера (например, /dir -> /dir/).

        Страница сохраняется под итоговым адресом, а старый адрес становится псевдонимом.
        Возвращает (ключ для сохранения, запись-псевдоним или None, адрес для относительных ссылок);
        ключ None — файл уже сохранён под другим адресом.
        """
        key = canonical(entry.url, self.opts.ignore_params)
        final_key = canonical(final_url, self.opts.ignore_params) if final_url else ""
        if not final_key or final_key == key:
            return key, None, entry.url
        existing = self.entries.get(final_key)
        if existing is not None and existing.local:
            entry.status, entry.local, entry.reason = "alias", existing.local, "переход"
            return None, None, ""
        alias = Entry(entry.url, "nav", entry.depth)
        alias.status, alias.reason = "alias", "переход"
        self.entries[key] = alias
        self.entries[final_key] = entry
        entry.url = strip_fragment(final_url)
        return final_key, alias, entry.url

    def _save(self, path, data):
        with open(path, "wb") as handle:
            handle.write(data)

    def _fetch_with_retries(self, entry):
        """Загружает адрес; None — остановлено пользователем."""
        kind = "page" if entry.kind in ("page", "nav") else "resource"
        attempts = 0
        approvals = 0                           # сколько раз пользователь сообщил, что проверка пройдена
        while True:
            with self._lock:
                wait = self._requests > 0         # перед каждым запросом, кроме самого первого, — пауза
                self._requests += 1
            if wait:
                self.stop_event.wait(self.opts.delay)
            if self.stop_event.is_set():
                return None
            began = time.monotonic()
            result = self.fetch(entry.url, kind, self.stop_event)
            attempts += 1
            if result.ok:
                with self._lock:
                    self._blocked_failures = 0
                return result
            if self.stop_event.is_set():
                return None
            if result.blocked:
                self._log("warn", "Сайт ограничивает доступ (HTTP %d): %s" % (result.status, short(entry.url)))
                reason = "доступ ограничен (HTTP %d)" % result.status
                with self._check_lock:              # подсчёт отказов и окна проверки — по одному потоку,
                    enough = False                 # иначе после решения об остановке окна продолжат появляться
                    if approvals == 1:             # первую проверку прошли, а адрес всё равно закрыт
                        with self._lock:
                            self._blocked_failures += 1
                            enough = self._blocked_failures >= 3
                            if enough:
                                self.stopped_early = True
                                self.stop_event.set()
                    if enough:
                        self._log("error", "Сайт не пускает программу даже после проверки. "
                                           "Копирование остановлено.")
                        self._fail(entry, reason)
                        return None
                    approved = (attempts < 3 and self.on_blocked is not None and not self.stop_event.is_set()
                                and bool(self.on_blocked(entry.url)))
                    if approved:
                        approvals += 1
                        continue                      # пользователь сообщил, что проверка пройдена
                if not approvals:
                    with self._lock:
                        self._blocked_failures = 0  # страницу пропустили — остальные копируются дальше
                self._fail(entry, reason)
                return None
            if (attempts < 2 and result.status == 0
                    and time.monotonic() - began < FAST_FAILURE_SECONDS):
                continue                          # быстрый сбой связи — одна повторная попытка
            self._fail(entry, result.error or ("HTTP %d" % result.status))
            return None

    def _fail(self, entry, reason):
        with self._lock:
            entry.status, entry.reason = "failed", reason
            self.stats["failed"] += 1
            if not self._errors_noted:
                self._errors_noted = True
                self._log("info", "Адреса, которые не удалось загрузить, записываются в файл «errors.txt» "
                                  "в папке копии.")
            if self.report is not None:
                self.report.add_error(reason, entry.url)
            self._log("error", "Ошибка [%s]: %s" % (reason, short(entry.url)))

    def _note_limit(self):
        """Страница сверх предела числа страниц: ссылка на неё ведёт на страницу-заглушку
        или остаётся адресом сайта. Сообщение выводится один раз, число таких страниц — в итогах."""
        self.limited_pages += 1
        if not self._limit_noted:
            self._limit_noted = True
            self._log("warn", "Достигнут предел числа страниц (%d). %sЧтобы сохранить и их, увеличьте "
                              "«Максимум страниц» и запустите копирование заново." % (
                                  self.opts.max_pages,
                                  "Ссылки на страницы сверх предела ведут на страницы-заглушки. "
                                  if self.opts.stubs else
                                  "Ссылки на страницы сверх предела останутся адресами сайта. "))

    def _count_skipped(self, reason):
        self.stats["skipped"] += 1
        self.skipped_by_reason[reason] += 1

    def _mark_skipped(self, entry, reason):
        entry.status, entry.reason = "skipped", reason
        self._count_skipped(reason)
        self._log("skip", "Пропущено (%s): %s" % (reason, short(entry.url)))

    def _report(self):
        with self._lock:
            stats = dict(self.stats)
        self.progress(stats)

    def _entry_page(self):
        """Локальный путь первой стартовой страницы, если она сохранена."""
        if not self.opts.start_urls:
            return None
        entry = self.entries.get(canonical(strip_fragment(self.opts.start_urls[0]), self.opts.ignore_params))
        return entry.local if entry is not None else None

    # ------------------------------------------------------------------ переписывание ссылок

    def _log(self, level, message):
        if self.report is not None:
            self.report.write(level, message)
        self.log(level, message)

    def _link_target(self, url, kind, from_local):
        """Чем заменить ссылку в сохранённом файле."""
        with self._lock:
            target = self.entries.get(canonical(url, self.opts.ignore_params))
            if target is not None and target.local:
                fragment = fragment_of(url)
                relative = posixpath.relpath(target.local, posixpath.dirname(from_local) or ".")
                return quote(relative, safe="/") + ("#" + fragment if fragment else "")
            if target is not None and target.status == "skipped":
                if kind in _EMBED_KINDS:
                    return NEUTRALIZE
                if kind == "script" and cats.category_by_extension(extension_of(url)) == "image":
                    return NEUTRALIZE                # картинка в скрипте — прозрачная точка, как и <img>
            if (self.opts.stubs and kind == "nav" and target is not None
                    and target.status in _STUB_STATES and target.reason != "другой сайт"):
                return self._stub(url, target.reason, from_local)   # адрес не вошёл в копию — страница-заглушка
            return url                                  # не сохранено — остаётся адрес в интернете

    def _stub(self, url, reason, from_local):
        """Локальный путь страницы-заглушки для ссылки на адрес, не попавший в копию.

        Страница создаётся при первой ссылке на адрес и затем используется всеми ссылками на него."""
        clean = strip_fragment(url)
        key = canonical(clean, self.opts.ignore_params)
        local = self.stubs.get(key)
        if local is None:
            local = STUB_DIR + "/" + stub_name(clean)
            owner = self._stub_names.setdefault(local, key)
            if owner != key:                           # разные адреса дали одинаковое имя файла
                local = "%s_%s.html" % (local[:-5], hashlib.sha1(key.encode("utf-8")).hexdigest()[:8])
                self._stub_names[local] = key
            self.stubs[key] = local
            self._write_stub(local, clean, reason)
        fragment = fragment_of(url)
        relative = posixpath.relpath(local, posixpath.dirname(from_local) or ".")
        return quote(relative, safe="/") + ("#" + fragment if fragment else "")

    def _write_stub(self, local, url, reason):
        """Сохраняет страницу-заглушки и один раз сообщает в журнал, откуда берутся такие страницы."""
        path = os.path.join(self.out_dir, *local.split("/"))
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self._save(path, stub_page(url, reason).encode("utf-8"))
        except OSError as error:
            self._log("warn", "Не удалось создать страницу-заглушку %s: %s" % (local, error))
            return
        if not self._stub_noted:
            self._stub_noted = True
            self._log("info", "Ссылки на адреса, не попавшие в копию, ведут на страницы-заглушки "
                              "в папке «%s»." % STUB_DIR)

    def _save_handler(self, entry, local):
        """Обработчик ссылок для файла, который сохраняется.

        Находит новые адреса и сразу заменяет ссылки на уже сохранённые файлы локальными путями.
        Остальные ссылки становятся полными адресами: после этого относительная ссылка в файле
        может быть только путём к файлу копии, и повторное переписывание её не трогает."""

        def handler(url, kind):
            if kind == "script":                       # адрес внутри скрипта: по нему не переходят и ничего не качают
                return self._link_target(url, kind, local)
            depth = entry.depth + 1 if kind == "nav" else entry.depth
            self._add(url, kind, depth)
            return self._link_target(url, kind, local)

        return handler

    def _rewrite_file(self, entry):
        """Заново переписывает ссылки в одном сохранённом файле."""
        path = os.path.join(self.out_dir, *entry.local.split("/"))
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError):
            return
        handler = lambda url, kind: self._link_target(url, kind, entry.local)
        folder = os.path.dirname(path)
        if entry.is_css:
            text = _CSS_CHARSET.sub('@charset "utf-8"', process_css(text, entry.url, handler, folder), count=1)
        else:
            text = process_html(text, entry.url, handler, local_dir=folder)
        self._save(path, text.encode("utf-8"))

    def _refresh_entry_pages(self):
        """Обновляет ссылки в стартовых страницах: их открывают, не дожидаясь конца копирования."""
        with self._rewrite_lock:                  # обновление из двух потоков не должно писать один файл
            with self._lock:
                pages = [entry for entry in self.entries.values()
                         if entry.status == "done" and entry.is_html and entry.depth == 0 and entry.kind == "page"]
            for entry in pages:
                self._rewrite_file(entry)

    def _measure_bytes(self):
        """Считает объём копии по файлам на диске: после переписывания ссылок страницы другого размера."""
        with self._lock:
            saved = [entry.local for entry in self.entries.values() if entry.status == "done" and entry.local]
            saved += list(self.stubs.values())
        total = 0
        for local in saved:
            try:
                total += os.path.getsize(os.path.join(self.out_dir, *local.split("/")))
            except OSError:
                pass
        with self._lock:
            self.stats["bytes"] = total

    def _rewrite_links(self):
        """Заменяет в сохранённых страницах и стилях оставшиеся ссылки на локальные копии."""
        with self._lock:
            saved = [entry for entry in self.entries.values() if entry.status == "done" and (entry.is_html or entry.is_css)]
        if not saved:
            return
        self._log("info", "Ссылки в сохранённых файлах переписываются на локальные копии…")
        self.progress(dict(self.stats, rewrite_done=0, rewrite_total=len(saved)))
        for index, entry in enumerate(saved, 1):
            self._rewrite_file(entry)
            if index % 50 == 0 or index == len(saved):
                self.progress(dict(self.stats, rewrite_done=index, rewrite_total=len(saved)))
