"""kubsat-viewer: desktop viewer for data received from the CubeSat stand.

Layer rule (enforced by tests/test_layers.py): ``ui, modes -> app -> sources -> core``.
Lower layers never import upper ones; ``core`` and ``sources`` never import Qt.
"""

from __future__ import annotations

__version__ = "0.1.0"
