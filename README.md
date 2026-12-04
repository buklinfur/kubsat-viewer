# kubsat-viewer

Настольный просмотрщик данных, принятых со стенда кубсата (хакатон ДПО «Кадры для космоса», НГУ).

Макет кубсата снимает камерой VC0706, снимок по частям передаётся на Землю по LoRa, к нему
привязывается телеметрия: координаты ГЛОНАСС, вектор на Солнце от ДСГ, обороты маховика, номер
ориентации. Приём по радио пишут другие участники и складывают результат в папку. kubsat-viewer
показывает эти снимки с телеметрией, отмечает неполные и битые и считает сводку: сколько объектов
заснято и с какими координатами.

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

Формат папки, которую ждёт программа, описан в [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md).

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
| `kubsat_viewer/core/` | модели, события, `SessionStore`, разбор контракта, сводка; без Qt |
| `kubsat_viewer/decoders/` | «что за байты»: протокол декодера, реестр, готовый JPEG; без Qt |
| `kubsat_viewer/sources/` | «откуда байты»: протокол источника, реестр, источник `folder`; без Qt |
| `kubsat_viewer/app/` | мост store→Qt, запуск источника в потоке, загрузка картинок, настройки |
| `kubsat_viewer/modes/` | режимы-плагины (`photo/`) и их реестр |
| `kubsat_viewer/ui/` | главное окно |
| `kubsat_viewer/cli.py` | точка входа `kubsat-viewer` |
| `vc0706/` | отдельный пакет: сборка JPEG из потока камеры VC0706, команда `vc0706-decode` ([vc0706/README.md](vc0706/README.md)) |
| `kubsat_viewer/exit_codes.py` | коды выхода |
| `kubsat_viewer/logging_setup.py` | настройка логирования |
| `tests/` | тесты pytest (`core/`, `decoders/`, `sources/`, `vc0706/` — без Qt; `gui/` — дымовые pytest-qt) |
| `tools/make_sample_session.py` | генератор тестовой сессии |
| `docs/` | архитектура, контракт данных, решения, план |
| `samples/` | сгенерированные данные (не в git) |
| `.github/workflows/ci.yml` | CI: три ОС × Python 3.11, 3.12 |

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
