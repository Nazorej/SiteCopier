"""Загрузка адресов через встроенный браузер (Chromium из PyQt6-WebEngine).

Браузер нужен, потому что многие сайты отдают страницы только настоящему браузеру:
проверяют JavaScript, выставляют cookie, выполняют переходы. Обходчик работает в
отдельных потоках, а объекты браузера — в главном потоке; класс BrowserBridge
связывает их: он отправляет запрос движку и ждёт результата.

Каждый запрос занимает свою страницу браузера (PageSlot). Страницы создаются, когда
свободных не осталось, поэтому несколько адресов загружаются одновременно — по одному
на каждый поток копирования.

Сообщения скриптов загруженных страниц не печатаются в консоль, иначе при запуске из командной
строки она заполняется сотнями строк о чужих скриптах. Непойманные ошибки скриптов сайта
программа запоминает для журнала копирования, а предупреждения браузера пропускает.
"""
import itertools
import json
import os
import shutil
import tempfile
import threading

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEngineLoadingInfo, QWebEnginePage, QWebEngineProfile

from .crawler import FetchResult

# Страница HTML, полученная браузером: адрес, код ответа, тип и готовый текст страницы.
_DOM_SCRIPT = """
(function () {
    var nav = (performance.getEntriesByType("navigation") || [{}])[0];
    var d = document.doctype, dt = "";
    if (d) {
        dt = "<!DOCTYPE " + d.name;
        if (d.publicId) { dt += ' PUBLIC "' + d.publicId + '"'; }
        if (d.systemId) { dt += ' "' + d.systemId + '"'; }
        dt += ">\\n";
    }
    return JSON.stringify({
        status: nav.responseStatus || 0,
        type: document.contentType || "",
        html: dt + document.documentElement.outerHTML
    });
})()
"""

# Коды ответа, при которых сайт может требовать проверки или входа
ATTENTION_STATUSES = {401, 403, 405, 406, 418, 429, 503}

_LOAD_SUCCEEDED = QWebEngineLoadingInfo.LoadStatus.LoadSucceededStatus
_LOAD_FAILED = QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus
# Статус «загрузка остановлена» появился в новых версиях Qt; в старых его нет.
_LOAD_STOPPED = getattr(QWebEngineLoadingInfo.LoadStatus, "LoadStoppedStatus", None)


def _same_address(first, second):
    return first == second or first.split("#", 1)[0] == second.split("#", 1)[0]


class ScriptMessages:
    """Запоминает непойманные ошибки в скриптах загруженных страниц.

    Предупреждения браузера (смешанное содержимое, ограничения разрешений, графика) к копии
    не относятся и не запоминаются. Ошибки с одним текстом считаются вместе."""

    LIMIT = 100          # сколько разных ошибок запоминается
    PAGES = 2            # сколько страниц перечисляется у одной ошибки

    def __init__(self):
        self._lock = threading.Lock()
        self._items = {}          # сообщение -> [сколько раз, адрес скрипта, адреса страниц]

    @staticmethod
    def is_script_error(message):
        """Непойманная ошибка скрипта: браузер начинает сообщение о ней словом Uncaught."""
        return message.startswith("Uncaught ") or message == "Script error."

    def add(self, message, source, page=""):
        if not self.is_script_error(message):
            return
        with self._lock:
            if message not in self._items and len(self._items) >= self.LIMIT:
                return
            item = self._items.setdefault(message, [0, source, []])
            item[0] += 1
            if page and len(item[2]) < self.PAGES and page not in item[2]:
                item[2].append(page)

    def snapshot(self):
        """Запомненные ошибки: [(сообщение, сколько раз, адрес скрипта, адреса страниц)]."""
        with self._lock:
            return [(message, item[0], item[1], list(item[2])) for message, item in self._items.items()]

    def clear(self):
        """Начинает подсчёт заново: браузер общий для всех копий, а журнал у каждой копии свой."""
        with self._lock:
            self._items = {}


class QuietPage(QWebEnginePage):
    """Страница, которая передаёт сообщения скриптов программе, а не в консоль."""

    def __init__(self, profile, parent, on_message):
        super().__init__(profile, parent)
        self._on_message = on_message

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
        levels = QWebEnginePage.JavaScriptConsoleMessageLevel
        if level in (levels.ErrorMessageLevel, levels.WarningMessageLevel):
            try:
                page = self.url().toString()
            except RuntimeError:                   # страница уже удаляется
                return
            self._on_message(message, sourceID, page)


class FetchJob:
    """Один запрос к движку браузера."""
    _numbers = itertools.count(1)

    def __init__(self, url, kind):
        self.id = next(FetchJob._numbers)
        self.url = url
        self.kind = kind                 # "page" — открыть как страницу, "resource" — скачать файл
        self.done = threading.Event()
        self.result = None


class PageSlot:
    """Страница браузера, которая загружает один адрес за раз."""

    def __init__(self, engine):
        self.engine = engine
        self.page = QuietPage(engine.profile, engine, engine.note_console_message)
        self.page.loadingChanged.connect(self.on_loading_changed)
        self.job = None                  # FetchJob, который загружается сейчас
        self.download = None             # QWebEngineDownloadRequest, когда качается файл
        self.waiting_download = False    # файл запрошен, ответ браузера ещё не пришёл
        self.loading = False             # идёт загрузка страницы
        self.loads = 0                   # загрузок подряд (перезагрузки после JS-проверки)
        self.checking = False            # файл не получен: адрес открыт как страница, чтобы узнать код ответа
        self.checked = False             # код ответа для файла уже уточнялся (второй раз не повторяется)
        self.timeout = QTimer(engine)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.on_timeout)
        self.settle = QTimer(engine)
        self.settle.setSingleShot(True)
        self.settle.timeout.connect(self.evaluate)
        self.stall = QTimer(engine)
        self.stall.setSingleShot(True)
        self.stall.timeout.connect(self.on_stall)

    def stop(self):
        self.timeout.stop()
        self.settle.stop()
        self.stall.stop()

    # ------------------------------------------------------------------ страницы

    def load(self, job):
        self.loading = True
        self.timeout.start(self.engine.PAGE_TIMEOUT_MS)
        self.page.load(QUrl(job.url))

    def on_loading_changed(self, info):
        if self.job is None or not (self.job.kind == "page" or self.checking):
            return
        status = info.status()
        if status == QWebEngineLoadingInfo.LoadStatus.LoadStartedStatus:
            self.loading = True
            self.loads += 1
            self.settle.stop()                      # страница перезагрузилась после JS-проверки — ждём её
            if self.loads > self.engine.MAX_LOADS:
                self.page.triggerAction(QWebEnginePage.WebAction.Stop)
                self.engine.finish(self, FetchResult(error="Слишком много переходов подряд"))
        elif status in (_LOAD_SUCCEEDED, _LOAD_FAILED, _LOAD_STOPPED):
            # «Неудача» бывает и у страниц с кодом 403 или 404: браузер показывает их текст,
            # а скрипт проверки на такой странице может сам перезагрузить её.
            self.loading = False
            self.settle.start(self.engine.SETTLE_MS)

    def evaluate(self):
        job = self.job
        if job is None or not (job.kind == "page" or self.checking) or self.download is not None \
                or self.waiting_download:
            return
        if self.loading:                           # идёт новая загрузка — результат будет после неё
            self.settle.start(500)
            return
        self.page.runJavaScript(_DOM_SCRIPT, lambda text: self.on_document(job, text))

    def on_document(self, job, text):
        if self.job is not job:
            return
        try:
            info = json.loads(text)
        except (TypeError, ValueError):
            self.engine.finish(self, FetchResult(error="Не удалось прочитать страницу"))
            return
        status = int(info.get("status") or 0)
        mime = info.get("type") or ""
        if self.checking:                          # уточняли код ответа для файла, который не получилось скачать
            if status in ATTENTION_STATUSES:
                # сайт не отдаёт файл: например, защищает картинки от прямых ссылок. Окно проверки
                # для файла не открывается — иначе сайт с такой защитой спрашивал бы о каждой картинке
                self.engine.finish(self, FetchResult(status=status, error="доступ ограничен (HTTP %d)" % status))
            elif status >= 400:
                self.engine.finish(self, FetchResult(status=status, error="HTTP %d" % status))
            elif status == 0:
                self.engine.finish(self, FetchResult(status=0, error="Файл не загрузился: сайт не отвечает"))
            else:
                self.engine.finish(self, FetchResult(error="Загрузка файла не завершилась"))
            return
        if status == 0:
            self.engine.finish(self, FetchResult(status=0, error="Страница не загрузилась: сайт не отвечает"))
        elif status >= 400:
            self.engine.finish(self, FetchResult(status=status, blocked=status in ATTENTION_STATUSES,
                                                 error="HTTP %d" % status))
        elif mime.split(";")[0].strip().lower() not in ("text/html", "application/xhtml+xml"):
            self.request_download()                 # браузер открыл не HTML (например, PDF) — качаем файл
        else:
            self.engine.finish(self, FetchResult(ok=True, status=status, mime=mime, html=info.get("html") or "",
                                                 final_url=self.page.url().toString()))

    def on_timeout(self):
        if self.job is None:
            return
        self.page.triggerAction(QWebEnginePage.WebAction.Stop)
        self.engine.finish(self, FetchResult(error="Превышено время ожидания"))

    # ------------------------------------------------------------------ файлы

    def request_download(self):
        """Просит браузер скачать адрес текущего запроса."""
        self.settle.stop()
        self.waiting_download = True
        self.engine.waiting.append(self)
        self.stall.start(self.engine.STALL_MS)
        self.page.download(QUrl(self.job.url))

    def accept_download(self, request):
        self.stop()
        self.waiting_download = False
        self.checking = False
        self.download = request
        request.setDownloadDirectory(self.engine.tmpdir)
        request.setDownloadFileName("%d.part" % self.job.id)
        request.stateChanged.connect(self.on_download_state)
        request.receivedBytesChanged.connect(self.on_download_progress)
        self.stall.start(self.engine.STALL_MS)
        request.accept()

    def on_download_progress(self):
        self.stall.start(self.engine.STALL_MS)      # файл передаётся — ожидание начинается заново

    def on_download_state(self, state):
        request = self.download
        if request is None or state == QWebEngineDownloadRequest.DownloadState.DownloadInProgress:
            return
        if state == QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            try:
                with open(os.path.join(self.engine.tmpdir, "%d.part" % self.job.id), "rb") as handle:
                    data = handle.read()
            except OSError:
                self.engine.finish(self, FetchResult(error="Не удалось прочитать скачанный файл"))
                return
            self.engine.finish(self, FetchResult(ok=True, status=200, mime=request.mimeType(), data=data,
                                                 final_url=request.url().toString()))
        else:
            self.download = None
            if not self.checked:
                self.check_status()      # браузер не называет причину — узнаем код ответа сервера
            else:
                self.engine.finish(self, FetchResult(error="Загрузка файла не завершилась"))

    def check_status(self):
        """Файл не получен: адрес открывается как страница, чтобы узнать код ответа сервера.

        Например, для файла, которого нет, браузер прерывает загрузку без пояснений, а страница
        по тому же адресу сразу показывает код 404. Файл, который сайт не отдаёт (403 и другие
        «закрытые» ответы), записывается с этим кодом; окно проверки открывается только для страниц."""
        self.checked = True
        self.checking = True
        self.stop()
        self.waiting_download = False
        if self in self.engine.waiting:
            self.engine.waiting.remove(self)
        self.loading = True
        self.loads = 0
        self.timeout.start(self.engine.PAGE_TIMEOUT_MS)
        self.page.load(QUrl(self.job.url))

    def on_stall(self):
        """Файл не передаётся дольше STALL_MS — ждать дольше смысла нет."""
        if self.job is None:
            return
        request = self.download
        self.engine.finish(self, FetchResult(error="Превышено время ожидания"))
        if request is not None:
            request.cancel()


class BrowserEngine(QObject):
    """Работает в главном потоке: открывает страницы и скачивает файлы по запросам обходчика."""
    requested = pyqtSignal(object)       # FetchJob из рабочего потока
    cancelling = pyqtSignal(int)         # номер запроса, который нужно прервать

    SETTLE_MS = 1500                     # пауза после загрузки: ждём перезагрузки после JS-проверки
    PAGE_TIMEOUT_MS = 60000              # страница должна загрузиться за это время
    STALL_MS = 60000                     # файл: если данные не приходят так долго, загрузка прекращается
    MAX_LOADS = 8                        # сколько перезагрузок подряд допустимо
    MAX_SLOTS = 8                        # больше страниц браузера не создаётся

    def __init__(self, data_dir, parent=None):
        super().__init__(parent)
        os.makedirs(data_dir, exist_ok=True)
        self.profile = QWebEngineProfile("copy", self)
        self.profile.setPersistentStoragePath(os.path.join(data_dir, "profile"))
        self.profile.setCachePath(os.path.join(data_dir, "cache"))
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        self._tmpdir = tempfile.mkdtemp(prefix="sitecopier-")
        self.profile.downloadRequested.connect(self._on_download_requested)
        self.script_messages = ScriptMessages()   # непойманные ошибки в скриптах страниц (см. clear и snapshot)
        self.slots = []                  # созданные страницы браузера
        self.waiting = []                # страницы, которые ждут начала загрузки файла
        self._pending = []               # запросы, ждущие свободной страницы
        self._closed = False

    @property
    def page(self):
        """Первая страница браузера (для служебных загрузок)."""
        return self.slots[0].page if self.slots else self._new_slot().page

    @property
    def tmpdir(self):
        return self._tmpdir

    def load_in_background(self, url):
        """Открывает адрес в скрытой странице (используется для проверки движка)."""
        self.page.load(QUrl(url))

    def shutdown(self):
        """Останавливает загрузки и освобождает объекты браузера.

        После этого движок больше не используется: cookie и кэш остаются на диске,
        и при следующем запуске будет создан новый движок с теми же данными.
        """
        if self._closed:
            return
        self._closed = True
        for job in self._pending:                     # дождаться объект уже не сможет
            job.result = FetchResult(error="Программа завершает работу")
            job.done.set()
        self._pending = []
        for slot in self.slots:
            if slot.job is not None:
                slot.job.result = FetchResult(error="Программа завершает работу")
                slot.job.done.set()
                slot.job = None
            slot.stop()
            if slot.download is not None:
                slot.download.cancel()
            slot.page.triggerAction(QWebEnginePage.WebAction.Stop)
            slot.page.deleteLater()                  # сначала страницы, затем профиль
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.profile.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    # ------------------------------------------------------------------ запросы обходчика

    def _new_slot(self):
        slot = PageSlot(self)
        self.slots.append(slot)
        return slot

    @pyqtSlot(object)
    def handle_request(self, job):
        if self._closed:
            job.result = FetchResult(error="Движок браузера закрыт")
            job.done.set()
            return
        slot = next((item for item in self.slots if item.job is None), None)
        if slot is None:
            if len(self.slots) < self.MAX_SLOTS:
                slot = self._new_slot()
            else:                                    # страниц меньше, чем потоков копирования: очередь
                self._pending.append(job)
                return
        self._start(slot, job)

    def _start(self, slot, job):
        slot.job = job
        slot.loads = 0
        slot.checking = slot.checked = False
        if job.kind == "page":
            slot.load(job)
        else:
            slot.request_download()

    def _start_next(self):
        if self._pending and not self._closed:
            slot = next((item for item in self.slots if item.job is None), None)
            if slot is not None:
                self._start(slot, self._pending.pop(0))

    @pyqtSlot(int)
    def handle_cancel(self, job_id):
        """Остановка: прерывает загрузку запроса с этим номером."""
        for job in self._pending:
            if job.id == job_id:
                self._pending.remove(job)
                job.result = FetchResult(error="Остановлено")
                job.done.set()
                return
        slot = next((item for item in self.slots if item.job is not None and item.job.id == job_id), None)
        if slot is None:
            return
        request = slot.download
        self.finish(slot, FetchResult(error="Остановлено"))
        if request is not None:
            request.cancel()
        else:
            slot.page.triggerAction(QWebEnginePage.WebAction.Stop)

    # ------------------------------------------------------------------ файлы

    @pyqtSlot(QWebEngineDownloadRequest)
    def _on_download_requested(self, request):
        """Отдаёт загрузку той странице, которая её ждала."""
        slot = self._slot_for_download(request) if not self._closed else None
        if slot is None:
            request.cancel()             # страницу открыла не программа (например, реклама): файл не нужен
            return
        slot.accept_download(request)

    def _slot_for_download(self, request):
        url = request.url().toString()
        if request.isSavePageDownload():
            return None
        for slot in self.waiting:                      # файл, который страница запросила сама
            if slot.job is not None and slot.download is None and _same_address(slot.job.url, url):
                return slot
        for slot in self.waiting:
            if slot.job is not None and slot.download is None:
                return slot                           # адрес в ответе браузера изменился — берём по очереди
        for slot in reversed(self.slots):             # ссылка вела на файл: страница превратилась в загрузку
            if slot.job is not None and slot.download is None \
                    and (slot.job.kind == "page" or slot.checking) and _same_address(slot.job.url, url):
                return slot
        return None

    # ------------------------------------------------------------------ общее

    def finish(self, slot, result):
        """Завершает запрос страницы и отдаёт результат потоку копирования."""
        job, slot.job, slot.download = slot.job, None, None
        slot.waiting_download = False
        if slot in self.waiting:
            self.waiting.remove(slot)
        slot.stop()
        if job is not None:
            job.result = result
            job.done.set()
        self._start_next()

    def note_console_message(self, message, source, page):
        """Сообщение скрипта страницы — запоминается для журнала, если это ошибка скрипта."""
        self.script_messages.add(message, source, page)


class BrowserBridge:
    """Вызывается из рабочего потока обходчика."""

    def __init__(self, engine):
        self.engine = engine

    def fetch(self, url, kind, cancel_event):
        job = FetchJob(url, "page" if kind == "page" else "resource")
        self.engine.requested.emit(job)
        while not job.done.wait(0.2):
            if cancel_event.is_set():
                self.engine.cancelling.emit(job.id)
                job.done.wait(10)
                break
        return job.result or FetchResult(error="Остановлено")
