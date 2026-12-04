"""Allows ``python -m kubsat_viewer``."""

from __future__ import annotations

import sys

from kubsat_viewer.cli import main

if __name__ == "__main__":
    sys.exit(main())
