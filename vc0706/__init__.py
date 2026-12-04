"""vc0706: assemble JPEG frames received from a VC0706 camera over a radio link.

Two recording formats: OFFSETS (``VC0706O1`` + records ``offset, length, data`` -- the main
one, holes stay in place and can be re-requested) and RAW_UART (the camera's answers
``76 <serial> 32 00 00 <data> 76 <serial> 32 00 00`` as received, possibly cut short, with
command echoes and noise between them). This package turns such a recording into the best
JPEG it can, with an honest report of what is missing.

Invariants:
- Standard library only; nothing here imports the kubsat-viewer application. The package can
  be copied or installed on its own.
- Decoding never raises on bad data: the result carries whatever was recovered plus warnings.
- The result depends only on the bytes, never on how they were split between ``feed`` calls.
"""

from __future__ import annotations

from vc0706.api import decode
from vc0706.assembler import Assembler, DecodeResult, InputFormat, detect
from vc0706.offsets import MAGIC

__version__ = "0.2.0"

__all__ = ["MAGIC", "Assembler", "DecodeResult", "InputFormat", "decode", "detect", "__version__"]
