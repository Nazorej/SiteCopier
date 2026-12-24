"""Отчёт о копировании в папке копии: «journal.txt» (все сообщения) и «errors.txt» (неудачные адреса).

Журнал в окне показывает только последние сообщения, а список ошибок из окна не скопировать.
Файлы позволяют прочитать ход копирования целиком и показать его другому человеку."""
import os
import threading
import time
from collections import Counter

JOURNAL_NAME = "journal.txt"
ERRORS_NAME = "errors.txt"
# имена файлов отчёта версий до 1.0.4: они удаляются, когда копию делают в ту же папку
OLD_REPORT_NAMES = ("Журнал.txt", "Ошибки.txt")
SCRIPT_ERROR_LIMIT = 100          # сколько разных ошибок скриптов перечисляется
SCRIPT_PAGES = 2                  # сколько страниц называется у одной ошибки скрипта


def _times(count):
    """«раз» или «раза» в нужной форме: 21 раз, 22 раза, 25 раз."""
    last, tens = count % 10, count % 100
    if last == 1 and tens != 11:
        return "%d раз" % count
    return "%d раза" % count if 2 <= last <= 4 and not 12 <= tens <= 14 else "%d раз" % count


class CopyReport:
    """Записывает сообщения копирования в файлы. Методы вызываются из нескольких потоков."""

    def __init__(self, out_dir, site=""):
        self.lock = threading.RLock()
        self.journal_path = os.path.join(out_dir, JOURNAL_NAME)
        self.errors_path = os.path.join(out_dir, ERRORS_NAME)
        self.site = site
        self.started = time.strftime("%d.%m.%Y %H:%M:%S")
        self.errors = []              # (время, причина, адрес)
        self.script_errors = []       # ошибки в скриптах сайта: (сообщение, сколько раз, адрес скрипта, страницы)
        self.outcome = "копирование идёт"
        self.stub_links = False        # ссылки на неудачные адреса ведут на страницы-заглушки
        self._journal = None
        try:                          # файлы прошлой копии в этой папке не нужны
            os.remove(self.errors_path)
        except OSError:
            pass
        for name in OLD_REPORT_NAMES:   # отчёты версий до 1.0.4 с русскими именами
            try:
                os.remove(os.path.join(out_dir, name))
            except OSError:
                pass
        try:
            self._journal = open(self.journal_path, "w", encoding="utf-8-sig", newline="\n")
        except OSError:
            self._journal = None      # папка закрыта для записи: об этом сообщит сохранение страниц

    def write(self, level, message):
        """Записывает сообщение в журнал с текущим временем (уровень нужен для совместимости с журналом окна)."""
        with self.lock:
            self._emit("[%s] %s" % (time.strftime("%H:%M:%S"), message))

    def add_error(self, reason, url):
        """Добавляет неудачный адрес и заново пишет список ошибок."""
        with self.lock:
            self.errors.append((time.strftime("%H:%M:%S"), reason, url))
            self._write_errors()

    def script_error(self, message, count=1, source="", pages=()):
        """Запоминает ошибку в скрипте сайта: сколько раз она была, в каком скрипте и на каких страницах."""
        with self.lock:
            self.script_errors.append((message, count, source, list(pages)[:SCRIPT_PAGES]))

    def finish(self, summary=None, stopped=False, crashed=False):
        """Дописывает итоги в журнал и закрывает файлы."""
        with self.lock:
            if crashed:
                self.outcome = "копирование прервано сбоем внутри программы"
            elif summary is None:
                self.outcome = "копирование остановлено"
            elif stopped:
                self.outcome = "копирование остановлено"
            else:
                self.outcome = "копирование завершено"
            self._emit("")
            self._emit(self.outcome[0].upper() + self.outcome[1:] + ".")
            if summary is not None:
                self._emit("Сохранено страниц: %d" % summary["pages"])
                self._emit("Сохранено других файлов: %d" % summary["files"])
                self._emit("Пропущено файлов: %d" % summary["skipped"])
                self._emit("Не удалось загрузить: %d" % summary["failed"])
                if summary.get("limited"):
                    self._emit("Не сохранено страниц сверх предела: %d" % summary["limited"])
                if summary.get("stubs"):
                    self._emit("Страниц-заглушек для ссылок на несохранённое: %d" % summary["stubs"])
                self._emit("Объём копии: %d байт" % summary["bytes"])
            if self.script_errors:
                self._emit("")
                self._emit("Ошибки в скриптах самого сайта (на копирование они не влияют):")
                for message, count, source, pages in self.script_errors:
                    self._emit("    %s" % message)
                    if source and source not in pages:
                        self._emit("        в скрипте %s" % source)
                    if pages:
                        self._emit("        на страницах: %s" % ", ".join(pages))
                    if count > max(len(pages), 1):
                        self._emit("        всего " + _times(count))
            self._write_errors()
            if self._journal is not None:
                try:
                    self._journal.close()
                except OSError:
                    pass
                self._journal = None

    def _emit(self, line):
        if self._journal is None:
            return
        try:
            self._journal.write(line + "\n")
            self._journal.flush()
        except (OSError, ValueError):
            pass                                  # записать не удалось: копирование продолжается

    def _write_errors(self):
        """Пишет «errors.txt»; пока ошибок нет, файла нет."""
        if not self.errors:
            return
        lines = ["Ошибки копирования",
                 "Сайт: %s" % (self.site or "не указан"),
                 "Начало копирования: %s" % self.started,
                 "Состояние: %s" % self.outcome,
                 "",
                 "Не удалось загрузить: %d" % len(self.errors)]
        reasons = Counter(reason for _stamp, reason, _url in self.errors)
        for reason, count in sorted(reasons.items(), key=lambda item: (-item[1], item[0])):
            lines.append("    %s — %d" % (reason, count))
        lines.append("")
        for stamp, reason, url in self.errors:
            lines.append("[%s] %s" % (stamp, reason))
            lines.append("        %s" % url)
        lines.append("")
        if self.stub_links:
            lines.append("Ссылки на эти адреса в копии ведут на страницы-заглушки: "
                         "на каждой указана причина и адрес в интернете.")
        else:
            lines.append("Ссылки на эти адреса в копии остались адресами в интернете: "
                         "со страницы копии такой адрес открывается на сайте.")
        try:
            with open(self.errors_path, "w", encoding="utf-8-sig", newline="\n") as handle:
                handle.write("\n".join(lines) + "\n")
        except OSError:
            pass
