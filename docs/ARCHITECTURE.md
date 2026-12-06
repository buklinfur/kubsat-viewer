# Архитектура

## Слои и правило зависимостей

```mermaid
flowchart TD
    ui["ui<br/>главное окно"] --> app
    modes["modes<br/>режимы-плагины"] --> app
    ui --> modes
    app["app<br/>Qt-клей: мост, потоки, картинки, настройки"] --> sources
    sources["sources<br/>«откуда байты»: Source, реестр, folder"] --> decoders
    decoders["decoders<br/>«что за байты»: Decoder, реестр, jpeg, адаптер vc0706"] --> core
    decoders -. "только vc0706_adapter.py" .-> vc0706
    vc0706["vc0706<br/>отдельный пакет, только stdlib"]
    sources --> core
    app --> core
    modes --> core
    ui --> core
    core["core<br/>модели, события, store, контракт, анализ"]
```

- Зависимости только вниз. Слой может пропускать уровни вниз (`modes -> core`), но никогда не
  смотрит вверх.
- `core`, `decoders` и `sources` не импортируют PySide6 (D-002, D-014). Это проверяет
  `tests/test_layers.py` по рангам `core < decoders < sources < app < modes < ui`.
- Две оси расширения (D-014): **источник** отвечает, откуда байты (папка, позже поток),
  **декодер** - что это за байты (готовый JPEG, позже сырой поток камеры). Источник выбирает
  декодер через `decoders.registry` и сам форматов не разбирает.
- Пакет `vc0706` (D-016) лежит рядом с `kubsat_viewer`, не импортирует его и сторонние
  библиотеки, имеет свою команду `vc0706-decode`. В приложении о нём знает только
  `decoders/vc0706_adapter.py`.
- `cli.py` - точка сборки: знает все слои, но новые источники, декодеры и режимы в него не
  вписываются - он берёт их из реестров (D-006).

## Модули

| Модуль | Назначение |
|---|---|
| `core/models.py` | Объекты-значения: `DataKind`, `TransferInfo`, `PhotoMeta`, `Photo`, `TelemetryRecord`, `TelemetryLog` |
| `core/events.py` | События источника: `ItemAdded`, `ItemUpdated`, `ItemRemoved`, `SourceError`; типы `Event`, `Emit` |
| `core/contract.py` | Разбор JSON-метаданных по `DATA_CONTRACT.md`; без исключений |
| `core/telemetry.py` | Разбор журнала ТМИ (JSON Lines), `Timeline`: время снимка, ближайшая запись каждого типа, ряды для графиков (D-023) |
| `decoders/base.py` | Протокол `Decoder`, результат `DecodedImage` (JPEG, полнота, карта докачки, пропуски) |
| `decoders/registry.py` | Реестр декодеров: сначала сигнатура, затем расширение |
| `decoders/jpeg.py` | Готовый JPEG: полнота по `transfer` или маркерам FFD8…FFD9 |
| `decoders/vc0706_adapter.py` | Адаптер пакета `vc0706`: `*.vc0706` → `DecodedImage` |
| `core/store.py` | `SessionStore` - единственное состояние сессии, подписка на изменения |
| `core/i18n.py` | Язык интерфейса: `tr()`, русский текст - ключ, английский из словаря (D-029) |
| `core/analysis.py` | Сводка «сколько заснято» и экспорт в CSV с ближайшей ТМИ |
| `core/objects.py` | Поиск картинок в белых рамках на снимке и группировка одинаковых в объекты, numpy и Pillow (D-027) |
| `sources/base.py` | Протокол `Source` и `SourceOpenError` |
| `sources/registry.py` | Реестр источников: имя → фабрика `(uri, *, watch)` |
| `sources/folder.py` | `FolderSource` - обход папки, выбор декодера по реестру, событие на каждый снимок и журнал ТМИ; при `watch` - опрос раз в 0,5 с (D-020) |
| `app/bridge.py` | `StoreBridge` - события из любого потока → `store.apply` в GUI-потоке → Qt-сигналы |
| `app/runner.py` | `SourceRunner` - запуск источника в `QThread`, остановка, смена сессии |
| `app/images.py` | `ImageLoader` - декодирование в `QThreadPool`, LRU-кэш миниатюр и кадров |
| `app/settings.py` | Последняя папка, геометрия окна, тема и язык (`QSettings`) |
| `app/theme.py` | Тема: Fusion со светлой или тёмной палитрой, «системная» следит за ОС; графики pyqtgraph перекрашиваются (D-029) |
| `app/export.py` | Диалог экспорта сводки в CSV (общий для меню и режима фото) |
| `modes/base.py` | Протокол `ViewMode` и `ModeContext` (что режим получает при создании) |
| `modes/registry.py` | Реестр режимов |
| `modes/photo/mode.py` | `PhotoMode` - собирает режим «Фото», следит за выбранным снимком |
| `modes/photo/model.py` | `PhotoListModel` поверх store и `FormatFilterProxy` (один вариант снимка на строку, D-024) |
| `modes/photo/viewer.py` | `ImageView` - просмотр с зумом колесом, «вписать», 1:1 |
| `modes/photo/upscale.py` | Апскейлер кадра: интерполяции и фильтры Pillow, без Qt (D-026) |
| `modes/photo/panels.py` | Панель снимка с ТМИ (длинные значения раскрываются) и панель сводки |
| `modes/photo/timeline.py` | Временная шкала снимков (pyqtgraph): метки по времени съёмки, покрытие ТМИ, щелчок выбирает снимок |
| `modes/photo/chunkbar.py` | Полоса «карта докачки» под кадром: принято, не принято, пропуски |
| `modes/objects/mode.py` | `ObjectsMode` - вкладка «Анализ объектов»: запуск в потоке, дерево объектов, кадр с рамками (D-027) |
| `modes/telemetry/mode.py` | `TelemetryMode` - дерево полей ТМИ и графики pyqtgraph с метками снимков (D-025) |
| `ui/main_window.py` | Главное окно: меню (в т.ч. «Вид»), вкладки режимов, строка статуса; `rebuild` - новое окно на смену языка |
| `cli.py` | Разбор аргументов, логирование, запуск GUI |
| `vc0706/offsets.py` | Разбор формата OFFSETS: заголовок `VC0706O1`, записи со смещением |
| `vc0706/frames.py` | Разбор потока UART на ответы READ_FBUF (ложные заголовки, эхо, мусор) |
| `vc0706/assembler.py` | `Assembler`, `DecodeResult`, `InputFormat`: определение формата, сборка, полнота, дыры |
| `vc0706/api.py`, `vc0706/cli.py` | `decode()` одним вызовом и команда `vc0706-decode` |
| `vc0706/testing.py` | Генератор синтетических записей (OFFSETS и сырой поток) для тестов и `tools/` |
| `exit_codes.py` | Коды выхода |
| `logging_setup.py` | Лог в файл (`platformdirs`) и в консоль при `-v` |

## Поток данных при открытии папки

```mermaid
sequenceDiagram
    participant U as Пользователь
    participant W as MainWindow
    participant R as SourceRunner
    participant T as QThread (рабочий)
    participant S as FolderSource
    participant B as StoreBridge
    participant St as SessionStore
    participant M as PhotoMode

    U->>W: Файл → Открыть папку
    W->>R: open("folder", path)
    R->>S: registry.create("folder", path)
    Note over R,S: ошибка открытия - прежняя сессия остаётся
    R->>R: остановить прежний источник
    R->>B: clear() → store.clear(), новое поколение, сигнал cleared
    R->>T: start(emit, привязанный к поколению)
    T->>S: start(emit)
    loop каждый файл
        S->>S: голова 16 байт → decoders.find → decode(raw, meta) → Photo
        S->>B: emit(ItemAdded(photo)) [рабочий поток]
        B-->>B: queued-сигнал в GUI-поток
        B->>St: apply(event)
        St->>B: listener(event)
        B->>M: item_added(photo)
    end
    opt watch (по умолчанию в окне)
        loop каждые 0,5 с до stop()
            S->>S: os.stat файлов и их .json
            S->>B: ItemAdded / ItemUpdated (изменился) / ItemRemoved (пропал)
        end
    end
    S-->>T: start() вернулся (без watch - сразу после обхода)
    T->>R: finished
```

Ключевое: источник ничего не знает о Qt и потоках, он только вызывает `emit`. Переход в
GUI-поток делает мост; store меняется только там (D-004). События, оставшиеся в очереди от
прежнего источника, отбрасываются по номеру поколения (D-011).

Картинки идут отдельной дорогой: модель списка и режим просят у `ImageLoader` миниатюру или
кадр, тот берёт `Photo.jpeg` (если декодер собрал JPEG из другого формата) или файл
`Photo.path` (D-015) и декодирует в `QThreadPool` и шлёт `ready(id, size, QImage)`; при `item_updated`
кэш этого снимка сбрасывается.

## Путь снимка из записи камеры

```mermaid
flowchart LR
    F["photos/0007.vc0706<br/>+ 0007.json"] --> S["FolderSource<br/>голова 16 байт"]
    S --> R["decoders.registry.find<br/>сигнатура VC0706O1 или 76 ?? 32 00 00 / .vc0706"]
    R --> A["vc0706_adapter<br/>expected_length = transfer.bytes_expected"]
    A --> V["vc0706.decode<br/>формат по первым байтам: OFFSETS или сырой поток"]
    V --> A
    A --> P["Photo<br/>jpeg = собранные байты, chunk_map, gaps"]
    P --> B["ItemAdded → store"]
    B --> L["ImageLoader<br/>декодирует Photo.jpeg"]
    B --> M["режим «Фото»<br/>кадр + карта докачки"]
```

Источник и загрузчик картинок формата не знают: первый спрашивает реестр, второй берёт байты
из `Photo.jpeg`. Пока программа приёма дописывает `0007.vc0706`, папка со слежением раз в
0,5 с декодирует его заново и шлёт `ItemUpdated`: режим «Фото» обновляет кадр, карту докачки и
процент на месте, не сбрасывая зум и выделение, а загрузчик показывает прежнюю картинку, пока
не готова новая. Живой источник (0.4) будет кормить те же байты в `vc0706.Assembler` по мере
прихода пакетов и слать те же `ItemUpdated`.

## Как подключится живой источник

1. Новый модуль `sources/<name>.py` с классом, реализующим `Source`: `start(emit)` блокирует
   рабочий поток, читает транспорт, по мере сборки снимка шлёт `ItemAdded`, затем `ItemUpdated`
   с новым объектом `Photo` (доля принятого растёт); `stop()` из другого потока прерывает чтение.
2. Одна строка регистрации в `sources/registry.py`.
3. Всё остальное - без изменений: `SourceRunner` уже держит источник в отдельном потоке, мост уже
   доставляет события, модель списка уже обрабатывает `item_updated`.

## Шаблоны

| Шаблон | Где | Зачем |
|---|---|---|
| Порты и адаптеры | `sources.base.Source` - порт, `FolderSource` - адаптер | ядро не зависит от того, откуда данные |
| Плагин + реестр | `sources/registry.py`, `modes/registry.py` | новый источник/режим без правки окна и CLI |
| Однонаправленный поток событий | источник → `emit` → мост → `store.apply` → подписчики | одна дорога изменений, легко отлаживать |
| Наблюдатель | `SessionStore.subscribe` | store не знает о своих читателях |
| Мост store→Qt | `StoreBridge` | превращает вызовы из любого потока в сигналы GUI-потока |
| Производитель-потребитель на QThread | `SourceRunner` | источник производит события в рабочем потоке, GUI потребляет |
| Qt Model/View | `PhotoListModel` + `QSortFilterProxyModel` | список поверх store, фильтр без копии данных |
| Стратегия + реестр | `Decoder` и `decoders/registry.py` | формат входа меняется без правки источника |
| Объект-значение | frozen dataclasses в `core/models.py` | безопасная передача между потоками, обновление = новый объект |
| Фасад | `SourceRunner.open/stop` | окно не управляет потоками напрямую |
| LRU-кэш | `ImageLoader` | миниатюры и кадры не декодируются повторно, память ограничена |

## Что сознательно не берём

- **DI-контейнер** - зависимостей мало, они передаются в конструкторах (`ModeContext`).
- **MVVM-фреймворк** - Qt Model/View и сигналов достаточно.
- **База данных** - данные сессии уже лежат в файлах, в памяти их сотни, не миллионы.
- **Глубокое наследование** - `Protocol` вместо абстрактных базовых классов; наследуемся только
  от классов Qt, где этого требует сам Qt.
