"""Tests for internnexus-core package imports and layering boundaries."""

from __future__ import annotations

import ast
import importlib
import pkgutil
from pathlib import Path

import internnexus_core

FORBIDDEN_TOP_LEVEL_IMPORTS = frozenset({"app", "backend", "pipeline", "internnexus_shared"})


def _iter_core_source_files() -> list[Path]:
    files: list[Path] = []
    for root in internnexus_core.__path__:
        files.extend(sorted(Path(root).rglob("*.py")))
    return files


def _find_forbidden_imports(source: str) -> list[str]:
    tree = ast.parse(source)
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level = alias.name.split(".", 1)[0]
                if top_level in FORBIDDEN_TOP_LEVEL_IMPORTS:
                    offenders.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            top_level = node.module.split(".", 1)[0]
            if top_level in FORBIDDEN_TOP_LEVEL_IMPORTS:
                offenders.append(node.module)
    return offenders


def test_core_package_imports():
    """Verify the core package and all its submodules import cleanly."""
    assert internnexus_core is not None

    imported: list[str] = []
    for _importer, modname, _ispkg in pkgutil.walk_packages(
        path=internnexus_core.__path__,
        prefix=internnexus_core.__name__ + ".",
    ):
        module = importlib.import_module(modname)
        assert module is not None
        imported.append(modname)

    assert len(imported) >= 11


def test_core_has_no_service_imports():
    """Core source files must never import backend, pipeline, or legacy shared modules."""
    files = _iter_core_source_files()
    assert len(files) >= 12  # __init__.py + at least 11 core modules

    violations: list[str] = []
    for path in files:
        source = path.read_text(encoding="utf-8")
        for forbidden in _find_forbidden_imports(source):
            violations.append(f"{path.name}: {forbidden}")

    assert violations == [], f"Forbidden imports in internnexus_core: {violations}"


def test_forbidden_import_scanner_detects_all_forms():
    """Regression guard ensuring the AST boundary scanner cannot pass vacuously."""
    sample = """
from typing import TYPE_CHECKING
import app.main
from app.models import Job
import pipeline
from pipeline.infra.settings import get_settings

if TYPE_CHECKING:
    from internnexus_shared.foo import bar

def helper():
    from backend.app import config
"""
    detected = _find_forbidden_imports(sample)
    assert set(detected) == {
        "app.main",
        "app.models",
        "pipeline",
        "pipeline.infra.settings",
        "internnexus_shared.foo",
        "backend.app",
    }
