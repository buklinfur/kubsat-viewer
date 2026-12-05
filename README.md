# kubsat-viewer

Настольный просмотрщик данных, принятых со стенда кубсата (хакатон ДПО «Кадры для космоса», НГУ).

Макет кубсата снимает камерой VC0706, снимок по частям передаётся на Землю по LoRa, наземная
станция пишет телеметрию (ТМИ: датчики Солнца и гироскопы ДСГ, маховики БДМ) в журнал
`*.jsonl`. Приём по радио пишут другие участники и складывают результат в папку. kubsat-viewer
показывает снимки с ближайшей по времени ТМИ каждого типа (ровно те поля, что есть в журнале),
отмечает неполные и битые, считает, сколько заснято, и строит графики ТМИ во времени с метками
снимков.

## Установка

Нужен [uv](https://docs.astral.sh/uv/). Python 3.11+ uv поставит сам.

```
uv sync
```

Для разработки (тесты, линтеры):

```
uv sync --extra dev
```

## Запуск

```
uv run python tools/make_sample_session.py samples/demo   # тестовая сессия
uv run kubsat-viewer samples/demo                          # открыть её
uv run kubsat-viewer --help
uv run python -m kubsat_viewer                             # то же, что kubsat-viewer
uv run vc0706-decode samples/demo/photos/img_0013.vc0706 --json   # декодер камеры отдельно
```

Сессия может содержать не только `*.jpg`, но и записи камеры `*.vc0706`: основной формат —
куски со смещениями (OFFSETS, `VC0706O1`), запасной — сырые байты с UART вместе с обрамлением
ответов. Как их писать программе приёма — [RADIO_CONTRACT.md](RADIO_CONTRACT.md). Путь такого
файла:
`*.vc0706 → folder → decoders.registry → vc0706_adapter → vc0706.decode → Photo`.
Пакет `vc0706` и его команду можно использовать без просмотрщика — см.
[vc0706/README.md](vc0706/README.md). Коды выхода `vc0706-decode`: 0 — полный кадр,
1 — частичный (файл записан), 2 — ошибка входа.

Ключи: `--source folder` — тип источника, `--no-watch` — прочитать папку один раз, не следя
за новыми и дописанными файлами (по умолчанию просмотрщик следит за папкой, пункт меню
«Файл → Следить за папкой»), `-v` — подробный лог в консоль, `--version`.
Лог всегда пишется в файл в каталоге логов пользователя (на Windows —
`%LOCALAPPDATA%\kubsat-viewer\Logs`).

Под кадром во вкладке «Фото» — «Увеличение»: множитель и алгоритм (ближайший сосед,
билинейная, бикубическая, Lanczos, сглаживание средним или медианой, резкость). Разницу
лучше смотреть в масштабе 1:1.

Вкладка «Анализ объектов» по кнопке «Анализировать» находит на снимках картинки в белых
рамках и считает, сколько разных снято (повторы не считаются). Таблица — строка на объект:
превью, сколько снимков, первое время, место в кадре, ближайшая ТМИ. Ниже — все снимки
выбранного объекта с данными ТМИ; щелчок показывает кадр с рамками. «Экспорт CSV…» пишет
строку на каждый снимок объекта с ближайшей записью ТМИ каждого типа.

Формат папки, которую ждёт программа, описан в [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md).

## Репетиция без стенда

Имитатор пишет снимки в папку так же, как программа приёма по [RADIO_CONTRACT.md](RADIO_CONTRACT.md):
сначала JSON снимка и строки ТМИ с записью `PHOTO` в `telemetry.jsonl`, затем куски кадра со скоростью LoRa, с потерями и перезапросами, в конце —
время окончания и счётчики. Два терминала в корне репозитория:

```
# терминал 1: три снимка из демо-сессии по 60 Б/с, 5 % потерь
uv run python tools/make_sample_session.py samples/demo
uv run python tools/simulate_downlink.py samples/demo/photos samples/live --count 3 --rate 60

# терминал 2: просмотрщик на той же папке (слежение включено по умолчанию)
uv run kubsat-viewer samples/live
```

Снимки появляются сами; выбранный кадр растёт на экране, дыры от потерянных кусков видны на
полосе под кадром и через несколько секунд закрываются перезапросом; в списке у принимаемого снимка — «приём… N%»,
галочка «Следовать за новым снимком» переключает на только что начатый. По окончании снимок
полный, в сводке — скорость в Б/с и доля повторов.

Ключи имитатора: `--rate` Б/с (60), `--chunk` байт на запрос (64), `--loss` доля потерянных
запросов (0.05), `--retry-after N` — перезапросить потерянный кусок через N следующих запросов
(8; `0` — только после всего кадра: тогда картинка стоит на первой дыре до конца передачи),
`--format offsets|raw` (`raw` — сырой поток: дыра остаётся навсегда),
`--count` сколько снимков (по умолчанию каждый файл SRC один раз, `0` — до Ctrl+C),
`--interval` пауза между снимками, с (5), `--seed`, `--speedup K` — ускорить время в K раз
(время в JSON остаётся «настоящим», Б/с в сводке не меняется). SRC — JPEG или папка с JPEG,
прочие файлы пропускаются. Ctrl+C завершает текущий снимок (`finished_at` в JSON), код
выхода 130.

## Проверки

```
uv run black --check .
uv run flake8
uv run mypy kubsat_viewer vc0706
uv run pytest
```

## Структура репозитория

| Путь | Назначение |
|---|---|
| `kubsat_viewer/core/` | модели, события, `SessionStore`, разбор контракта и журнала ТМИ, сводка; без Qt |
| `kubsat_viewer/decoders/` | «что за байты»: протокол декодера, реестр, готовый JPEG; без Qt |
| `kubsat_viewer/sources/` | «откуда байты»: протокол источника, реестр, источник `folder`; без Qt |
| `kubsat_viewer/app/` | мост store→Qt, запуск источника в потоке, загрузка картинок, настройки |
| `kubsat_viewer/modes/` | режимы-плагины (`photo/`, `telemetry/`) и их реестр |
| `kubsat_viewer/ui/` | главное окно |
| `kubsat_viewer/cli.py` | точка входа `kubsat-viewer` |
| `vc0706/` | отдельный пакет: сборка JPEG из потока камеры VC0706, команда `vc0706-decode` ([vc0706/README.md](vc0706/README.md)) |
| `kubsat_viewer/exit_codes.py` | коды выхода |
| `kubsat_viewer/resources/` | иконка приложения: `icon.svg` (исходник), `icon.ico`, PNG по размерам |
| `kubsat_viewer/logging_setup.py` | настройка логирования |
| `tests/` | тесты pytest (`core/`, `decoders/`, `sources/`, `vc0706/` — без Qt; `gui/` — дымовые pytest-qt) |
| `tools/make_sample_session.py` | генератор тестовой сессии |
| `tools/simulate_downlink.py` | имитатор передачи по LoRa для репетиции без стенда |
| `docs/` | архитектура, контракт данных, решения, план |
| `samples/` | сгенерированные данные (не в git) |
| `.github/workflows/ci.yml` | CI: три ОС × Python 3.11, 3.12 |

## Сборка exe и установщика (Windows)

PyInstaller и Inno Setup в зависимости проекта не входят (D-022). Inno Setup ставится один раз:
`winget install JRSoftware.InnoSetup --scope user`.

```
uv run --with pyinstaller pyinstaller --noconfirm --windowed --name kubsat-viewer --icon "$PWD\kubsat_viewer\resources\icon.ico" --add-data "$PWD\kubsat_viewer\resources:kubsat_viewer\resources" --specpath build --workpath build --distpath dist kubsat_viewer/__main__.py
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" /DAppVersion=0.1.0 installer\kubsat-viewer.iss
```

Результат: `dist\kubsat-viewer\kubsat-viewer.exe` (папка целиком) и
`dist\installer\kubsat-viewer-<версия>-setup.exe`. Установщик по умолчанию ставит для текущего
пользователя без прав администратора; ярлык в «Пуске», на рабочем столе — по галочке.
Иконка (`kubsat_viewer/resources/`, исходник `icon.svg`) вшивается в exe и установщик; пути в
`--icon` и `--add-data` абсолютные, потому что относительные PyInstaller считает от `--specpath`.
Окно без консоли, лог — в `%LOCALAPPDATA%\kubsat-viewer\Logs`. Версию в `/DAppVersion`
держите равной `version` из `pyproject.toml`.

## Известные проблемы на Windows

- Если Smart App Control (политика управления приложениями) блокирует `black.exe`,
  `pytest.exe` и т.п. в `.venv`, запускайте их как модули: `uv run python -m pytest`.
- black не работает на Python 3.12.5 (ошибка самого Python); используйте 3.11, 3.12.4 или
  3.12.6+.

## Документация

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — слои, модули, поток данных, шаблоны.
- [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) — формат входных данных.
- [docs/DECISIONS.md](docs/DECISIONS.md) — журнал решений.
- [docs/ROADMAP.md](docs/ROADMAP.md) — план работ.

## Лицензия

MIT, см. [LICENSE](LICENSE).
