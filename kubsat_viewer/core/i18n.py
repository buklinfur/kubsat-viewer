"""Interface language: Russian source texts, English by a plain dictionary.

Invariants: the texts in the code are Russian and are their own keys; ``tr`` returns them
as they are for ``ru`` and their English for ``en``, or the Russian text if a translation
is missing (never raises). Texts with values use ``str.format`` fields after ``tr``, so one
key covers every value. The language is read when a widget is built, so a switch takes
effect in widgets built after it (the main window is rebuilt for that).
"""

from __future__ import annotations

LANGUAGES = {"ru": "Русский", "en": "English"}

_language = "ru"


def set_language(language: str) -> None:
    global _language
    _language = language if language in LANGUAGES else "ru"


def language() -> str:
    return _language


def tr(text: str) -> str:
    if _language == "ru":
        return text
    return EN.get(text, text)


EN: dict[str, str] = {
    # menus and window
    "&Файл": "&File",
    "&Открыть папку…": "&Open folder…",
    "&Следить за папкой": "&Watch folder",
    "Показывать новые и дописанные снимки по мере приёма": (
        "Show new and growing photos as they are received"
    ),
    "&Экспорт сводки…": "&Export summary…",
    "В&ыход": "E&xit",
    "&Вид": "&View",
    "&Тема": "&Theme",
    "Системная": "System",
    "Светлая": "Light",
    "Тёмная": "Dark",
    "&Язык": "&Language",
    "&Справка": "&Help",
    "&О программе": "&About",
    "О программе {app}": "About {app}",
    "Просмотр данных со стенда кубсата: снимки камеры и ТМИ.": (
        "Viewer for CubeSat stand data: camera photos and telemetry."
    ),
    "Хакатон ДПО «Кадры для космоса», НГУ.": '"Personnel for Space" hackathon, NSU.',
    "Открыть папку сессии": "Open session folder",
    "Открыть папку": "Open folder",
    "Не удалось открыть {folder}:\n{exc}": "Cannot open {folder}:\n{exc}",
    "Слежение": "Watching",
    "Не удалось открыть заново:\n{exc}": "Cannot open again:\n{exc}",
    "Нет открытой сессии": "No session open",
    "слежение": "watching",
    "загрузка…": "loading…",
    "готово": "done",
    "Снимков: {n}": "Photos: {n}",
    "Ошибок: {n}": "Errors: {n}",
    "Экспорт сводки": "Export summary",
    "Не удалось записать {path}:\n{exc}": "Cannot write {path}:\n{exc}",
    # photo tab
    "Фото": "Photos",
    "Формат:": "Format:",
    "Один снимок в нескольких файлах: какой показывать": (
        "One photo in several files: which one to show"
    ),
    "Следовать за новым снимком": "Follow the newest photo",
    "Выбирать каждый снимок, который появился в сессии": (
        "Select every photo that appears in the session"
    ),
    "Вписать": "Fit",
    "нет": "none",
    "Увеличение:": "Upscale:",
    "Увеличить снимок алгоритмом; смотреть лучше в 1:1": (
        "Enlarge the photo by an algorithm; best viewed at 1:1"
    ),
    "Выберите снимок": "Select a photo",
    "Откройте папку сессии": "Open a session folder",
    "Без времени: {n}": "Without time: {n}",
    "Загрузка…": "Loading…",
    "Не удалось показать снимок:\n{msg}": "Cannot show the photo:\n{msg}",
    "Принято {n} байт начала кадра,\nданных изображения в нём пока нет": (
        "Received {n} bytes of the frame start,\nno image data in it yet"
    ),
    "ТМИ есть; разрывы - паузы (передача снимка)": (
        "Telemetry present; gaps are pauses (a photo being sent)"
    ),
    "полный": "complete",
    "повреждён": "damaged",
    "приём…": "receiving…",
    "пустой": "empty",
    "без данных": "no data",
    "частичный": "partial",
    "{n} Б": "{n} B",
    "{n} КБ": "{n} KB",
    "Принято {p}": "Received {p}",
    "{a} из {b} байт": "{a} of {b} bytes",
    "Принято {n} байт · ожидаемый размер неизвестен": "Received {n} bytes · expected size unknown",
    "Нет байт: {list}": "Missing bytes: {list}",
    " и ещё {n}": " and {n} more",
    "Пропуск после байта {n}, позиция в кадре неизвестна": (
        "Gap after byte {n}, position in the frame unknown"
    ),
    "Показать в проводнике": "Show in folder",
    "Поле": "Field",
    "Значение": "Value",
    "Снимок": "Photo",
    "Файл": "File",
    "Время": "Time",
    "Статус": "Status",
    "ТМИ": "Telemetry",
    "Дополнительно": "Extra",
    "Предупреждения": "Warnings",
    "нет данных": "no data",
    "по записи PHOTO в ТМИ": "from the PHOTO telemetry record",
    "из JSON снимка": "from the photo JSON",
    "из имени файла": "from the file name",
    "время файла, т.е. конец приёма": "file time, i.e. end of reception",
    "в момент снимка": "at the moment of the photo",
    "на {d} раньше снимка": "{d} before the photo",
    "на {d} позже снимка": "{d} after the photo",
    "{d} д {h} ч": "{d} d {h} h",
    "{h} ч {m} мин": "{h} h {m} min",
    "{m} мин {s} с": "{m} min {s} s",
    "{s} с": "{s} s",
    "{n} эл.": "{n} items",
    "{n} полей": "{n} fields",
    "Снимков: {n} · полных: {c} · частичных: {p}": "Photos: {n} · complete: {c} · partial: {p}",
    "Экспорт CSV…": "Export CSV…",
    "Ближайший сосед": "Nearest neighbour",
    "Ближайший + среднее": "Nearest + mean",
    "Билинейная": "Bilinear",
    "Бикубическая": "Bicubic",
    "Медиана + бикубическая": "Median + bicubic",
    "Бикубическая + резкость": "Bicubic + sharpen",
    # telemetry tab
    "Телеметрия": "Telemetry",
    "Вся запись": "Whole record",
    "Показать весь период ТМИ, а не только период снимков": (
        "Show the whole telemetry period, not only the photos' period"
    ),
    "В папке нет ТМИ (файлов *.jsonl с записями)": (
        "No telemetry in the folder (*.jsonl files with records)"
    ),
    "записей ТМИ: {n}": "telemetry records: {n}",
    "в период снимков ТМИ нет, включите «Вся запись»": (
        'no telemetry in the photos\' period, turn on "Whole record"'
    ),
    "отметьте поля слева": "check fields on the left",
    # objects tab
    "Анализ объектов": "Object analysis",
    "Анализировать": "Analyse",
    "Нажмите «Анализировать»: найти картинки на снимках и сгруппировать": (
        'Press "Analyse" to find the pictures in the photos and group them'
    ),
    "Выберите снимок объекта": "Select a photo of an object",
    "Экспорт объектов": "Export objects",
    "Анализ: {done} из {total}…": "Analysing: {done} of {total}…",
    "Различных объектов: {n} (повторных снимков: {repeats}).": (
        "Distinct objects: {n} (repeated photos: {repeats})."
    ),
    "Снимков: {n}, с найденными картинками: {found}.": "Photos: {n}, with pictures found: {found}.",
    "Ещё {n} - слишком тёмные, в счёт не идут.": "{n} more are too dark and not counted.",
    "Сессия изменилась - результат устарел, запустите анализ снова.": (
        "The session has changed - the result is outdated, run the analysis again."
    ),
    "тёмный, не засчитан": "dark, not counted",
    "не декодируется: {exc}": "cannot decode: {exc}",
    "№": "No.",
    "Объект": "Object",
    "Снимков": "Photos",
    "Снимки (щелчок - кадр с разметкой)": "Photos (click - frame with marks)",
    "Первый снимок": "First photo",
    "ТМИ рядом": "Nearest telemetry",
}
