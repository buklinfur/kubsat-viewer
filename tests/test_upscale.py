from __future__ import annotations

import pytest
from PIL import Image

from kubsat_viewer.modes.photo.upscale import FACTORS, MAX_SIDE, METHODS, allowed_factor, upscale


def checker(width: int = 16, height: int = 12) -> Image.Image:
    img = Image.new("RGB", (width, height))
    img.putdata(
        [(255, 255, 255) if (x + y) % 2 else (0, 0, 0) for y in range(height) for x in range(width)]
    )
    return img


@pytest.mark.parametrize("method", list(METHODS))
@pytest.mark.parametrize("factor", FACTORS)
def test_every_method_enlarges_exactly(method: str, factor: int) -> None:
    src = checker()
    out = upscale(src, factor, method)
    assert out.size == (16 * factor, 12 * factor) and out.mode == "RGB"
    assert src.size == (16, 12)


def test_nearest_keeps_pixels_and_smoothing_does_not() -> None:
    near = upscale(checker(), 4, "Ближайший сосед")
    assert len(near.getcolors() or []) == 2
    assert len(upscale(checker(), 4, "Билинейная").getcolors() or []) > 2


def test_big_frame_is_enlarged_less() -> None:
    assert allowed_factor(640, 480, 8) == MAX_SIDE // 640
    assert allowed_factor(3000, 10, 2) == 1
    out = upscale(Image.new("L", (MAX_SIDE, 4)), 4, "Lanczos")
    assert out.size == (MAX_SIDE, 4) and out.mode == "RGB"
