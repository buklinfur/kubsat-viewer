"""vc0706: assemble JPEG frames from the raw UART byte stream of a VC0706 camera.

The camera answers READ_FBUF (0x32) with ``76 <serial> 32 00 00 <data> 76 <serial> 32 00 00``;
a radio link records those bytes, possibly cut short, with command echoes and noise between
answers. This package turns such a recording into the best JPEG it can, with an honest report
of what is missing.

Invariants:
- Standard library only; nothing here imports the kubsat-viewer application. The package can
  be copied or installed on its own.
- Decoding never raises on bad data: the result carries whatever was recovered plus warnings.
- The result depends only on the bytes, never on how they were split between ``feed`` calls.
"""

from __future__ import annotations

from vc0706.api import decode
from vc0706.assembler import Assembler, DecodeResult, InputFormat

__version__ = "0.1.0"

__all__ = ["Assembler", "DecodeResult", "InputFormat", "decode", "__version__"]
