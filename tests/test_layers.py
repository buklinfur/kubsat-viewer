"""Enforces the layer rule: ``core`` and ``sources`` never import Qt or upper layers."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "kubsat_viewer"
PURE_LAYERS = ("core", "sources")
FORBIDDEN_TOP = {"PySide6", "PyQt5", "PyQt6", "shiboken6", "pytestqt"}
FORBIDDEN_LAYERS = {"app", "modes", "ui"}


def _imported_modules(tree: ast.AST, package: str) -> list[str]:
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


def _violations(module: str) -> list[str]:
    parts = module.split(".")
    if parts[0] in FORBIDDEN_TOP:
        return [module]
    if parts[0] == "kubsat_viewer" and len(parts) > 1 and parts[1] in FORBIDDEN_LAYERS:
        return [module]
    return []


def _layer_files() -> list[Path]:
    files = [p for layer in PURE_LAYERS for p in sorted((PACKAGE_ROOT / layer).rglob("*.py"))]
    assert files, "no files found: layer test would pass vacuously"
    return files


@pytest.mark.parametrize(
    "path", _layer_files(), ids=lambda p: p.relative_to(PACKAGE_ROOT).as_posix()
)
def test_pure_layers_do_not_import_qt_or_upper_layers(path: Path) -> None:
    rel = path.relative_to(PACKAGE_ROOT.parent).with_suffix("")
    # Both "pkg/mod.py" and "pkg/__init__.py" resolve relative imports against "pkg".
    package_parts = list(rel.parts[:-1])
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    bad = [v for m in _imported_modules(tree, ".".join(package_parts)) for v in _violations(m)]
    assert not bad, f"{rel.as_posix()} imports forbidden modules: {sorted(set(bad))}"


def test_checker_detects_violations() -> None:
    source = "import PySide6\nfrom ..app import bridge\nfrom kubsat_viewer.ui import x\n"
    found = [
        v
        for m in _imported_modules(ast.parse(source), "kubsat_viewer.core")
        for v in _violations(m)
    ]
    assert "PySide6" in found
    assert "kubsat_viewer.app" in found
    assert "kubsat_viewer.ui" in found
