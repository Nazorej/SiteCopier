#!/usr/bin/env python3
"""Запуск программы: двойной щелчок по файлу или команда  python SiteCopier.pyw

Адреса сайтов программа не хранит в коде: их вводят в окне программы,
а список введённых адресов сохраняется в файле настроек settings.ini рядом с программой.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def show_in_window(title, text):
    """Показывает сообщение в окне системными средствами (PyQt может быть не установлен).
    Возвращает True, если окно показано."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)      # Windows; 0x10 — значок ошибки
        return True
    except (AttributeError, OSError, RuntimeError):
        pass
    try:
        import tkinter.messagebox
        tkinter.messagebox.showerror(title, text)
        return True
    except Exception:
        return False


def report(title, text):
    """Выводит сообщение: в консоль, если она есть, иначе в окно."""
    if sys.stderr is not None and sys.stderr.isatty():
        print(text, file=sys.stderr)
    elif not show_in_window(title, text) and sys.stderr is not None:
        print(text, file=sys.stderr)


def main():
    try:
        from sitecopier.ui import main as run_app
    except ImportError as error:
        if str(error).startswith("No module named"):        # не установлена одна из библиотек
            report("SiteCopier: не хватает библиотеки",
                   "Не хватает библиотеки: %s\n\nУстановите зависимости командой:\n"
                   "    pip install -r requirements.txt" % error)
            return 1
        report("SiteCopier: программа не запустилась", "%s\n\n%s" % (error, _hint()))
        return 1
    try:
        return run_app()
    except Exception as error:                              # ошибка до появления окна
        if sys.stderr is not None and sys.stderr.isatty():
            raise
        report("SiteCopier: программа не запустилась", "%s: %s\n\n%s" % (type(error).__name__, error, _hint()))
        return 1


def _hint():
    return "Установите зависимости командой:\n    pip install -r requirements.txt\n" \
           "Подробности — в README.md, раздел «Установка и запуск»."


if __name__ == "__main__":
    sys.exit(main())
