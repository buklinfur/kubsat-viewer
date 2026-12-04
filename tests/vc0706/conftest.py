from __future__ import annotations

import io

import pytest
from PIL import Image


def make_jpeg(seed: int = 0, size: tuple[int, int] = (160, 120)) -> bytes:
    image = Image.effect_noise(size, 40 + seed).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


@pytest.fixture(scope="session")
def jpeg() -> bytes:
    return make_jpeg()
