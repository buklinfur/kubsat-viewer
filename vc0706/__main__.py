"""Allows ``python -m vc0706`` as an alias of ``vc0706-decode``."""

from __future__ import annotations

import sys

from vc0706.cli import main

if __name__ == "__main__":
    sys.exit(main())
