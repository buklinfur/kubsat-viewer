"""Process exit codes. The only place where exit code numbers are defined."""

from __future__ import annotations

from typing import Final

SUCCESS: Final = 0
ERR_SOURCE: Final = 1
ERR_INVALID_INPUT: Final = 2
ERR_CONFIG: Final = 3
ERR_RUNTIME: Final = 4
INTERRUPTED: Final = 130  # stopped with Ctrl+C (128 + SIGINT, as shells report it)
ERR_UNKNOWN: Final = 99
