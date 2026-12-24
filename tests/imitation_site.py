"""Локальная имитация сайта для проверки движка браузера без выхода в интернет.

Адреса построены по образцу страниц на PHP с параметрами и якорями,
есть переходы сервера, ошибки 404 и 403, проверка через cookie на JavaScript,
стили, картинки, аудио, видео, документы и архив, страница .htm с параметром,
скрипт с ошибкой и предупреждениями браузера, ссылка, собранная внутри скрипта
страницы, файл, передача которого зависает, и страница с опечатками в адресах.

Запуск отдельно (для просмотра вручную):  python tests/imitation_site.py [порт]
"""
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

# Крошечный корректный PNG 4x2 пикселя, собранный вручную (чтобы не зависеть от PIL)
_RAW = b"".join(b"\x00" + bytes([40, 90, 200, 255] * 4) for _ in range(2))


def _chunk(kind, data):
    return kind + len(data).to_bytes(4, "big") + data + (zlib.crc32(kind + data) & 0xFFFFFFFF).to_bytes(4, "big")


PNG = (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", (4).to_bytes(4, "big") + (2).to_bytes(4, "big") + bytes([8, 6, 0, 0, 0]))
       + _chunk(b"IDAT", zlib.compress(_RAW)) + _chunk(b"IEND", b""))
PDF = b"%PDF-1.4\n1 0 obj<<>>\nendobj\n%%EOF\n"
PORT = [0]


def page(title, body, status=200):
    text = ("<!DOCTYPE html><html lang='ru'><head><meta charset='utf-8'>"
            "<title>%s</title><link rel='stylesheet' href='/style.css'>"
            "<link rel='stylesheet' href='/print.css' media='print'>"
            "<script src='/js/app.js'></script></head><body>%s</body></html>" % (title, body))
    return status, {"Content-Type": "text/html; charset=utf-8"}, text.encode("utf-8")


# страница «вход обязателен»: форма без отправки и без ссылок, чтобы обходчику некуда было идти
BLOCKED_BODY = ("<div style='max-width:520px;margin:56px auto;padding:28px 36px;font:16px/1.5 sans-serif;"
                "color:#222;border:1px solid #d5d8de;border-radius:8px'>"
                "<h1 style='font-size:22px;margin:0 0 8px'>Доступ закрыт</h1>"
                "<p style='margin:0'>Эта страница доступна только зарегистрированным читателям.</p>"
                "<p style='margin:16px 0 4px'><label>Имя<br><input name='login' style='padding:6px;width:220px'></label></p>"
                "<p style='margin:4px 0'><label>Пароль<br><input type='password' name='password' "
                "style='padding:6px;width:220px'></label></p>"
                "<p style='margin:12px 0 0'><button type='button' style='padding:6px 20px'>Войти</button></p>"
                "</div>")


def nav():
    return ("<div id='Menu'><a href='/news.php'>Архив</a> | "
            "<a href='/topics.php?issue=25#Menu'>Темы</a> | "
            "<a href='/challenge.php'>Проверка</a> | "
            "<a href='/blocked.php'>Закрыто</a> | "
            "<a href='/old.php'>Старый адрес</a> | <a href='/dir'>Папка</a> | "
            "<a href='/missing.php'>Нет такой</a> | <a href='http://localhost:%d/other.php'>Другой сайт</a></div>"
            % PORT[0])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _send(self, status, headers, body):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        query = parse_qs(parts.query, keep_blank_values=True)

        def param(name):
            return query.get(name, [""])[0]

        cookies = self.headers.get("Cookie", "")
        if path == "/news.php":
            self._send(*page("Архив", nav() + "<h1>Архив</h1><img src='/images/logo.png' alt=''>"
                             "<img src='getimage.php?id=3' alt=''>"
                             "<img src='http://localhost:%d/images/logo.png' alt=''>"
                             "<a href='/download.php?id=7'>Архив</a> "
                             "<a href='/docs/readme.pdf'>Документ</a><a href='/manual.pdf'>Руководство</a>"
                             "<a href='/audio/song.mp3'>Песня</a> "
                             "<a href='/works/tom2.htm?p=106'>Том 2, часть 106</a>"
                             "<audio src='/audio/song.mp3' controls></audio>"
                             "<video src='/video/clip.mp4' poster='/images/poster.jpg' controls></video>" % PORT[0]))
        elif path == "/works/tom2.htm":
            # страница вида .htm с номером части в параметре адреса
            self._send(*page("Том 2", nav() + "<h1>Том 2, часть %s</h1>"
                             "<a href='tom2.htm?p=93'>Часть 93</a> <a href='tom2.htm'>Начало</a>"
                             % param("p")))
        elif path == "/topics.php":
            self._send(*page("Темы", nav() + "<h1>Темы выпуска %s</h1>" % param("issue") +
                             "<a href='topic.php?issue=%s&section=1'>Тема 1</a>" % param("issue")))
        elif path == "/topic.php":
            self._send(*page("Тема", nav() + "<h1>Тема %s выпуска %s</h1>" % (param("section"), param("issue")) +
                             "<a href='/article.php?article_id=3262&section=1&issue='>Статья</a>"))
        elif path == "/article.php":
            self._send(*page("Статья", nav() + "<h1>Статья %s</h1><p>Текст статьи.</p>" % param("article_id")))
        elif path == "/challenge.php":
            if "passed=1" in cookies:
                self._send(*page("После проверки", nav() + "<h1>Проверка пройдена</h1>"))
            else:
                # как на сайтах с защитой: код 403 и скрипт, который ставит cookie и перезагружает страницу
                body = ("<html><head><meta charset='utf-8'></head><body>Проверка…"
                        "<script>document.cookie='passed=1; path=/'; location.reload();</script></body></html>")
                self._send(403, {"Content-Type": "text/html; charset=utf-8"}, body.encode("utf-8"))
        elif path == "/gate.php":
            # пускает только после того, как пользователь «прошёл» проверку в окне браузера
            if "human=1" in cookies:
                self._send(*page("За воротами", "<h1>Доступ открыт</h1><p>Ссылок на другие страницы нет.</p>"))
            else:
                self._send(*page("Доступ закрыт", "<h1>Доступ закрыт</h1>", status=403))
        elif path == "/blocked.php":
            # сайт не пускает без входа: одна страница без ссылок, чтобы обходчику некуда было идти
            self._send(*page("Доступ закрыт", BLOCKED_BODY, status=403))
        elif path == "/missing.php":
            self._send(*page("Не найдено", "<h1>Страница не найдена</h1>", status=404))
        elif path == "/old.php":
            self._send(301, {"Location": "/new.php"}, b"")
        elif path == "/dir":
            self._send(301, {"Location": "/dir/"}, b"")
        elif path == "/dir/":
            # ссылка на другую страницу собрана внутри скрипта страницы
            self._send(*page("Папка", nav() + "<h1>index</h1><a href='../new.php'>Новая</a>"
                             "<script>crumbs = '<a href=\"http://127.0.0.1:%d/news.php#Menu\">Архив</a>';"
                             "</script>" % PORT[0]))
        elif path == "/new.php":
            self._send(*page("Новая", nav() + "<h1>Новая страница</h1>"))
        elif path == "/other.php":
            self._send(*page("Другой сайт", "<h1>Страница другого сайта</h1>"))
        elif path == "/style.css":
            self._send(200, {"Content-Type": "text/css"},
                       b"body { background: url('/images/bg.png') no-repeat; }")
        elif path == "/print.css":
            self._send(200, {"Content-Type": "text/css"}, b"@media print { body { color: black; } }")
        elif path == "/typo.php":
            # опечатка в странице сайта: адрес картинки записан как src=\"/…\",
            # а одной из картинок на сайте нет
            self._send(*page("Опечатка", "<h1>Страница с опечатками</h1>"
                             '<img src=\"/images/logo.png\" border=0 alt="Значок">'
                             "<img src='/images/missing.png' alt='Нет'><img src='/images/missing.png' alt='Тоже нет'>"
                             "<img src='/images/private.png' alt='Закрыто'>"))
        elif path == "/images/private.png":
            # файл, который сайт не отдаёт напрямую (например, защита от прямых ссылок)
            self._send(403, {"Content-Type": "text/plain"}, b"Forbidden")
        elif path == "/js/app.js":
            # как на настоящих сайтах: в скрипте есть вызов несуществующей функции,
            # а браузер печатает предупреждения о смешанном содержимом и ограничении разрешений
            self._send(200, {"Content-Type": "text/javascript"},
                       b"console.log('ok');\nopenSideMenu();\n"
                       b"console.warn('Mixed Content: The page was loaded over HTTPS, but requested an insecure "
                       b"frame. This request has been blocked.');\n"
                       b"console.error('Permissions policy violation: compute-pressure is not allowed in this "
                       b"document.');\n")
        elif path == "/slow.php":
            # файл, который сервер начинает передавать и затем надолго замолкает
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"PK\x03\x04" + bytes(100))
            self.wfile.flush()
            time.sleep(4)
            self.wfile.write(bytes(884))
        elif path in ("/images/logo.png", "/getimage.php", "/images/bg.png"):
            self._send(200, {"Content-Type": "image/png"}, PNG)
        elif path == "/images/poster.jpg":
            self._send(200, {"Content-Type": "image/jpeg"}, b"\xff\xd8\xff\xe0" + bytes(300))
        elif path == "/audio/song.mp3":
            self._send(200, {"Content-Type": "audio/mpeg"}, b"ID3" + bytes(600))
        elif path == "/video/clip.mp4":
            self._send(200, {"Content-Type": "video/mp4"}, bytes([0, 0, 0, 0x18]) + b"ftypmp42" + bytes(900))
        elif path in ("/docs/readme.pdf", "/manual.pdf"):
            self._send(200, {"Content-Type": "application/pdf"}, PDF)
        elif path == "/download.php":
            self._send(200, {"Content-Type": "application/zip",
                             "Content-Disposition": "attachment; filename=issue.zip"},
                       b"PK\x03\x04" + bytes(500))
        elif path == "/data.json":
            self._send(200, {"Content-Type": "application/json"}, b'{"ok": true}')
        else:
            self._send(*page("Не найдено", "<h1>Страница не найдена</h1>", status=404))


class ImitationSite:
    """Имитация сайта в отдельном потоке; открывается на 127.0.0.1, порт выбирает система."""

    def __init__(self, port=0):
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        PORT[0] = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self):
        return "http://127.0.0.1:%d" % PORT[0]

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    import sys

    site = ImitationSite(int(sys.argv[1]) if len(sys.argv) > 1 else 0)
    site.start()
    print("Имитация сайта: %s/news.php" % site.url, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        site.stop()
