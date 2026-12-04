"""Exit codes of ``vc0706-decode``. The only place where they are defined."""

from __future__ import annotations

from typing import Final

COMPLETE: Final = 0  # a whole frame was written
PARTIAL: Final = 1  # a frame was written, but it is incomplete
ERR_INPUT: Final = 2  # nothing written: missing input, no READ_FBUF responses, write error
