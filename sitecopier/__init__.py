"""SiteCopier — программа для сохранения копии сайта на диск."""
import os

__version__ = "1.0.5"


def _quiet_chromium_log():
    """Убирает из консоли служебные сообщения Chromium уровня ERROR — например,
    «handshake failed … net_error -100», когда сайт обрывает соединение.

    Это не ошибки программы, но при запуске из командной строки они выглядят как сбой.
    Флаг действует, только если он задан до загрузки модулей браузера, поэтому выставляется
    при импорте пакета. Флаги, заданные пользователем в QTWEBENGINE_CHROMIUM_FLAGS, сохраняются."""
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "log-level" not in flags:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --log-level=3").strip()


_quiet_chromium_log()
