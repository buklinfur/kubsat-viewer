"""Algorithmic upscaling of a frame for the photo view: interpolation and simple filters.

Invariants: only Pillow, no Qt and no neural networks; every method enlarges exactly
``factor`` times on both sides and returns a new RGB image, the input is left as is.
The result's longer side never exceeds ``MAX_SIDE``: the factor is lowered instead, so a big
frame cannot freeze the GUI thread.
"""

from __future__ import annotations

from collections.abc import Callable

from PIL import Image, ImageFilter

FACTORS = (2, 3, 4, 8)
MAX_SIDE = 2560

_R = Image.Resampling


def _resize(img: Image.Image, factor: int, how: _R) -> Image.Image:
    return img.resize((img.width * factor, img.height * factor), how)


def _nearest_mean(img: Image.Image, factor: int) -> Image.Image:
    # Blocks of the nearest neighbour averaged over one block: a box-filter interpolation.
    return _resize(img, factor, _R.NEAREST).filter(ImageFilter.BoxBlur(factor / 2))


def _median_bicubic(img: Image.Image, factor: int) -> Image.Image:
    # The median removes JPEG speckles of a tiny frame before they get enlarged.
    return _resize(img.filter(ImageFilter.MedianFilter(3)), factor, _R.BICUBIC)


def _bicubic_sharp(img: Image.Image, factor: int) -> Image.Image:
    sharpen = ImageFilter.UnsharpMask(radius=factor, percent=120, threshold=2)
    return _resize(img, factor, _R.BICUBIC).filter(sharpen)


METHODS: dict[str, Callable[[Image.Image, int], Image.Image]] = {
    "Ближайший сосед": lambda img, f: _resize(img, f, _R.NEAREST),
    "Ближайший + среднее": _nearest_mean,
    "Билинейная": lambda img, f: _resize(img, f, _R.BILINEAR),
    "Бикубическая": lambda img, f: _resize(img, f, _R.BICUBIC),
    "Lanczos": lambda img, f: _resize(img, f, _R.LANCZOS),
    "Медиана + бикубическая": _median_bicubic,
    "Бикубическая + резкость": _bicubic_sharp,
}


def allowed_factor(width: int, height: int, factor: int) -> int:
    """``factor`` lowered so that the result fits ``MAX_SIDE``; at least 1."""
    return max(1, min(factor, MAX_SIDE // max(width, height, 1)))


def upscale(img: Image.Image, factor: int, method: str) -> Image.Image:
    """Enlarge ``img`` by ``factor`` (lowered by ``allowed_factor``) with ``METHODS[method]``."""
    factor = allowed_factor(img.width, img.height, factor)
    rgb = img.convert("RGB")
    return rgb.copy() if factor == 1 else METHODS[method](rgb, factor)
