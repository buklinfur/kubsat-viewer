from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from kubsat_viewer.core import i18n
from kubsat_viewer.core.i18n import EN, set_language, tr

PACKAGE = Path(__file__).resolve().parents[2] / "kubsat_viewer"


@pytest.fixture(autouse=True)
def russian_after() -> Iterator[None]:
    yield
    set_language("ru")


def keys_in_code() -> set[str]:
    """Literal arguments of ``tr`` and the Russian texts passed to it through tables."""
    keys: set[str] = set()
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "tr":
                arg = node.args[0] if node.args else None
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    keys.add(arg.value)
    from kubsat_viewer.modes.objects.mode import TABLE_COLUMNS
    from kubsat_viewer.modes.photo.panels import _TIME_SOURCES
    from kubsat_viewer.modes.photo.upscale import METHODS

    keys.update(TABLE_COLUMNS, _TIME_SOURCES.values(), (m for m in METHODS if m != "Lanczos"))
    return keys


def test_russian_is_the_source_and_english_comes_from_the_dictionary() -> None:
    assert i18n.language() == "ru" and tr("Фото") == "Фото"
    set_language("en")
    assert tr("Фото") == "Photos"
    assert tr("нет такого текста") == "нет такого текста"
    set_language("fr")
    assert i18n.language() == "ru"


def test_every_text_of_the_interface_has_english() -> None:
    missing = sorted(keys_in_code() - EN.keys())
    assert not missing


def test_translations_keep_format_fields_and_use_plain_hyphens() -> None:
    for ru, en in EN.items():
        assert re.findall(r"{\w*}", ru) == re.findall(r"{\w*}", en), ru
        assert "—" not in ru + en
        assert not re.search("[А-Яа-яЁё]", en), en
