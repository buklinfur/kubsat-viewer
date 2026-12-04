from __future__ import annotations

from pytestqt.qtbot import QtBot

from kubsat_viewer.core.models import PhotoMeta, TransferInfo
from kubsat_viewer.modes.photo.chunkbar import (
    MISSING,
    RECEIVED,
    UNKNOWN,
    ChunkMapBar,
    Segment,
    caption,
    segments,
)
from tests.factories import photo


def test_segments_with_known_total() -> None:
    assert segments(((0, 60),), 100) == [Segment(RECEIVED, 0, 60), Segment(MISSING, 60, 100)]
    assert segments(((0, 10), (20, 30)), 30) == [
        Segment(RECEIVED, 0, 10),
        Segment(MISSING, 10, 20),
        Segment(RECEIVED, 20, 30),
    ]


def test_segments_with_unknown_total() -> None:
    assert segments(((0, 60),), None) == [Segment(RECEIVED, 0, 60), Segment(UNKNOWN, 60, 60)]
    assert segments((), None) == [Segment(UNKNOWN, 0, 0)]


def partial(**changes: object) -> object:
    p = photo("cut.vc0706", complete=False)
    return type(p)(**{**p.__dict__, **changes})


def test_caption_with_expected_size() -> None:
    p = partial(
        completeness=0.6,
        chunk_map=((0, 9216),),
        meta=PhotoMeta(transfer=TransferInfo(bytes_expected=15360)),
    )
    assert caption(p) == "Принято 60% · 9 216 из 15 360 байт"  # type: ignore[arg-type]


def test_caption_unknown_size_and_gap() -> None:
    p = partial(completeness=None, chunk_map=((0, 5000),), gaps=(1200,))
    text = caption(p)  # type: ignore[arg-type]
    assert "ожидаемый размер неизвестен" in text
    assert "Пропуск после байта 1 200, позиция в кадре неизвестна" in text


def test_bar_hidden_for_complete_and_drawn_for_partial(qtbot: QtBot) -> None:
    bar = ChunkMapBar()
    qtbot.addWidget(bar)
    bar.show()
    bar.show_photo(photo("ok.jpg"))
    assert bar.isHidden()
    p = partial(completeness=None, chunk_map=((0, 5000),), gaps=(1200,))
    bar.show_photo(p)  # type: ignore[arg-type]
    assert not bar.isHidden()
    assert bar.bar.gaps == (1200,)
    bar.bar.repaint()  # paints breaks and the unknown tail without errors
    bar.show_photo(None)
    assert bar.isHidden()
