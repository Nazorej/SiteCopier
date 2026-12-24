"""Категории файлов, которые можно не сохранять при копировании сайта."""

# (ключ категории, подпись в интерфейсе)
CATEGORIES = (
    ("audio", "Аудио"),
    ("video", "Видео"),
    ("image", "Изображения"),
    ("document", "Документы"),
    ("archive", "Архивы"),
)

# Расширения по категориям. Сюда не включены слова, которые часто бывают
# частью адреса страницы без расширения (img, pages, key, war и т. п.).
# Расширения перечислены через пробел; _words() превращает текст в набор слов
# (frozenset("mp3 wav") был бы набором отдельных букв, и ни одно расширение не нашлось бы).


def _words(text):
    """Набор слов из текста (слова разделены пробелами и переводами строк)."""
    return frozenset(text.split())


EXTENSIONS = {
    "audio": _words("""
        mp3 wav ogg oga opus m4a aac flac wma ape aiff aif mid midi mka amr
        au snd ra ram m3u pls xspf
    """),
    "video": _words("""
        avi mp4 m4v mov mkv webm wmv flv mpg mpeg mpe 3gp 3g2 ogv ts mts
        m2ts vob rm rmvb asf m2v m3u8 f4v asx
    """),
    "image": _words("""
        jpg jpeg jpe jfif png webp gif tiff tif bmp ico svg svgz psd psb eps
        heic heif avif jxl tga dds cr2 cr3 nef dng arw orf xcf exr hdr icns
    """),
    "document": _words("""
        pdf doc docx docm dotm xls xlt xlsx xlsm xltx ppt pot pps pptx pptm
        odp odt ods odg rtf txt csv tsv djvu djv fb2 epub mobi azw azw3 chm
        xps oxps md ps tex
    """),
    "archive": _words("""
        zip 7z rar iso tar gz tgz bz2 tbz xz txz zst tzst lz lzma lzh lha arj
        cab dmg deb rpm apk msi jar z uue zpaq
    """),
}

# Категория по типу ссылки, если у адреса нет расширения
# (например, getimage.php?id=7 внутри <img src>).
KIND_CATEGORY = {"image": "image", "audio": "audio", "video": "video"}

# MIME-тип -> категория (проверка после загрузки, когда расширение ничего не говорит).
def mime_category(mime):
    """Возвращает ключ категории для MIME-типа или None."""
    mime = (mime or "").split(";")[0].strip().lower()
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("audio/"):
        return "audio"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("application/") and (
        mime[12:].startswith(("zip", "x-7z", "vnd.rar", "x-rar", "x-tar", "gzip", "x-gzip",
                              "x-bzip2", "x-xz", "x-zstd", "vnd.android", "java-archive", "x-iso9660"))
    ):
        return "archive"
    if mime.startswith("text/") and mime[5:] in ("plain", "csv", "tsv", "rtf"):
        return "document"
    if mime in ("application/pdf", "application/rtf", "application/epub+zip") or (
        mime.startswith("application/vnd.")
        and mime[16:].startswith(("msword", "ms-excel", "ms-powerpoint", "oasis.opendocument",
                                  "openxmlformats-officedocument", "apple.pages", "apple.numbers"))
    ):
        return "document"
    return None


# MIME-тип -> расширения (первое — основное). Пустой кортеж: расширение не добавлять.
MIME_EXTS = {
    "text/html": ("html",),
    "application/xhtml+xml": ("html",),
    "text/css": ("css",),
    "text/javascript": ("js",),
    "application/javascript": ("js",),
    "application/x-javascript": ("js",),
    "application/json": ("json",),
    "text/plain": ("txt",),
    "text/xml": ("xml",),
    "application/xml": ("xml",),
    "image/png": ("png",),
    "image/jpeg": ("jpg", "jpeg"),
    "image/gif": ("gif",),
    "image/webp": ("webp",),
    "image/svg+xml": ("svg",),
    "image/x-icon": ("ico",),
    "image/vnd.microsoft.icon": ("ico",),
    "image/bmp": ("bmp",),
    "image/tiff": ("tif", "tiff"),
    "font/woff": ("woff",),
    "font/woff2": ("woff2",),
    "application/font-woff": ("woff",),
    "application/x-font-woff": ("woff",),
    "font/ttf": ("ttf",),
    "font/otf": ("otf",),
    "application/x-font-ttf": ("ttf",),
    "application/vnd.ms-fontobject": ("eot",),
    "audio/mpeg": ("mp3",),
    "audio/wav": ("wav",),
    "audio/x-wav": ("wav",),
    "audio/wave": ("wav",),
    "audio/ogg": ("ogg",),
    "audio/mp4": ("m4a",),
    "audio/aac": ("aac",),
    "audio/flac": ("flac",),
    "video/mp4": ("mp4",),
    "video/webm": ("webm",),
    "video/ogg": ("ogv",),
    "video/quicktime": ("mov",),
    "video/x-msvideo": ("avi",),
    "video/mpeg": ("mpg",),
    "application/pdf": ("pdf",),
    "application/zip": ("zip",),
    "application/x-zip-compressed": ("zip",),
    "application/gzip": ("gz",),
    "application/x-gzip": ("gz",),
    "application/x-tar": ("tar",),
    "application/x-7z-compressed": ("7z",),
    "application/vnd.rar": ("rar",),
    "application/x-rar-compressed": ("rar",),
    "application/octet-stream": (),
    "binary/octet-stream": (),
}


def category_by_extension(ext):
    """Ключ категории по расширению (без точки) или None."""
    ext = (ext or "").lower()
    for key, exts in EXTENSIONS.items():
        if ext in exts:
            return key
    return None


def category_label(key):
    """Русское название категории по ключу."""
    return dict(CATEGORIES).get(key, key)


def extension_for_mime(mime):
    """Основное расширение для MIME-типа: None — тип неизвестен, "" — не добавлять."""
    exts = MIME_EXTS.get((mime or "").split(";")[0].strip().lower())
    if exts is None:
        return None
    return exts[0] if exts else ""


def is_html_mime(mime):
    mime = (mime or "").split(";")[0].strip().lower()
    return mime in ("text/html", "application/xhtml+xml")


def is_css_mime(mime):
    mime = (mime or "").split(";")[0].strip().lower()
    return mime == "text/css"
