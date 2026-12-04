"""Enforces the dependency rules of CLAUDE.md with ``ast`` (no imports are executed).

- Layers depend only downward: ``ui -> modes -> app -> sources -> decoders -> core``.
- ``core``, ``decoders`` and ``sources`` never import Qt.
- Package ``vc0706`` imports only the standard library and itself; inside
  ``kubsat_viewer`` only ``decoders/vc0706_adapter.py`` may import it.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_ROOT = ROOT / "kubsat_viewer"
VC0706_ROOT = ROOT / "vc0706"

RANK = {"core": 0, "decoders": 1, "sources": 2, "app": 3, "modes": 4, "ui": 5}
QT_FREE = {"core", "decoders", "sources"}
QT_MODULES = {"PySide6", "PyQt5", "PyQt6", "shiboken6", "pytestqt"}
VC0706_ADAPTER = PACKAGE_ROOT / "decoders" / "vc0706_adapter.py"


def imported_modules(tree: ast.AST, package: str) -> list[str]:
    """Absolute dotted names of everything ``tree`` imports; ``package`` resolves relatives."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                base = parts[: len(parts) - node.level + 1]
                module = ".".join(base + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            names.append(module)
            names.extend(f"{module}.{alias.name}" for alias in node.names)
    return names


def violations(layer: str, module: str, *, may_import_vc0706: bool = False) -> list[str]:
    """Problems with ``module`` imported from a file of ``layer`` (a key of ``RANK``)."""
    parts = module.split(".")
    if parts[0] in QT_MODULES and layer in QT_FREE:
        return [f"{module} (Qt in a Qt-free layer)"]
    if parts[0] == "vc0706" and not may_import_vc0706:
        return [f"{module} (only decoders/vc0706_adapter.py may import vc0706)"]
    if parts[0] == "kubsat_viewer" and len(parts) > 1:
        target = parts[1]
        if target == "cli":
            return [f"{module} (the CLI is the composition root)"]
        if target in RANK and RANK[target] > RANK[layer]:
            return [f"{module} (upward: {layer} -> {target})"]
    return []


def _parse(path: Path) -> tuple[ast.AST, str]:
    rel = path.relative_to(ROOT).with_suffix("")
    # Both "pkg/mod.py" and "pkg/__init__.py" resolve relative imports against "pkg".
    package = ".".join(rel.parts[:-1])
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path)), package


def _layer_files() -> list[Path]:
    files = [p for layer in RANK for p in sorted((PACKAGE_ROOT / layer).rglob("*.py"))]
    assert files, "no files found: layer test would pass vacuously"
    return files


@pytest.mark.parametrize(
    "path", _layer_files(), ids=lambda p: p.relative_to(PACKAGE_ROOT).as_posix()
)
def test_layer_imports(path: Path) -> None:
    layer = path.relative_to(PACKAGE_ROOT).parts[0]
    tree, package = _parse(path)
    bad = [
        v
        for m in imported_modules(tree, package)
        for v in violations(layer, m, may_import_vc0706=path == VC0706_ADAPTER)
    ]
    assert not bad, f"{path.relative_to(ROOT).as_posix()}: {sorted(set(bad))}"


def test_top_level_modules_do_not_import_vc0706() -> None:
    for path in sorted(PACKAGE_ROOT.glob("*.py")):
        tree, package = _parse(path)
        assert not [m for m in imported_modules(tree, package) if m.split(".")[0] == "vc0706"]


def test_vc0706_uses_only_stdlib() -> None:
    allowed = set(sys.stdlib_module_names) | {"vc0706"}
    for path in sorted(VC0706_ROOT.rglob("*.py")) if VC0706_ROOT.is_dir() else []:
        tree, package = _parse(path)
        bad = {m for m in imported_modules(tree, package) if m.split(".")[0] not in allowed}
        assert not bad, f"{path.relative_to(ROOT).as_posix()} imports {sorted(bad)}"


def test_checker_detects_violations() -> None:
    source = (
        "import PySide6\nfrom ..app import bridge\nfrom kubsat_viewer.ui import x\n"
        "from kubsat_viewer.sources import folder\nimport vc0706\n"
    )
    found = [
        v
        for m in imported_modules(ast.parse(source), "kubsat_viewer.core")
        for v in violations("core", m)
    ]
    text = " ".join(found)
    for name in ("PySide6", "kubsat_viewer.app", "kubsat_viewer.ui", "kubsat_viewer.sources"):
        assert name in text
    assert "vc0706 (only" in text
    assert violations("decoders", "vc0706.api", may_import_vc0706=True) == []
    assert violations("app", "PySide6.QtCore") == []
    assert violations("sources", "kubsat_viewer.decoders.registry") == []
    assert violations("decoders", "kubsat_viewer.sources.base") != []
    assert violations("modes", "kubsat_viewer.ui.main_window") != []
