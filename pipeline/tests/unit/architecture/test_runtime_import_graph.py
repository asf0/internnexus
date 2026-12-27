"""Runtime import graph structural tests.

Walks the AST of runtime/ and repositories/ to enforce lazy-import discipline
and verify the walker captures stdlib, third-party, and internal imports.
"""

from __future__ import annotations

import ast
from typing import Any

import pytest

from pipeline.tests.paths import PKG_ROOT

TARGET_DIRS = ("runtime", "repositories")


class _ImportGraphVisitor(ast.NodeVisitor):
    """Collect imports while tracking whether they occur in a function."""

    def __init__(self, source_file: str) -> None:
        self.source_file = source_file
        self.function_stack: list[str] = []
        self.edges: list[dict[str, Any]] = []

    @property
    def kind(self) -> str:
        if self.function_stack:
            return f"lazy-in-{self.function_stack[-1]}"
        return "top-level"

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.edges.append(
                {
                    "source_file": self.source_file,
                    "from_module": alias.name,
                    "imported_names": [alias.name],
                    "kind": self.kind,
                }
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = f"{'.' * node.level}{node.module or ''}"
        self.edges.append(
            {
                "source_file": self.source_file,
                "from_module": module,
                "imported_names": [alias.name for alias in node.names],
                "kind": self.kind,
            }
        )


def _build_graph() -> dict[str, Any]:
    """Walk all .py files in target directories and build import graph."""
    all_edges: list[dict[str, Any]] = []

    for target in TARGET_DIRS:
        target_dir = PKG_ROOT / target
        if not target_dir.exists():
            continue
        for pyfile in sorted(target_dir.rglob("*.py")):
            if "__pycache__" in pyfile.parts:
                continue
            rel = str(pyfile.relative_to(PKG_ROOT))
            visitor = _ImportGraphVisitor(rel)
            visitor.visit(ast.parse(pyfile.read_text()))
            all_edges.extend(visitor.edges)

    return {"edges": all_edges}


@pytest.fixture(scope="module")
def current_graph() -> dict[str, Any]:
    return _build_graph()


class TestRuntimeImportGraph:
    def test_lazy_imports_captured(self, current_graph: dict[str, Any]) -> None:
        """Only the documented optional ctypes import may remain lazy."""
        lazy = [e for e in current_graph["edges"] if e["kind"].startswith("lazy-in-")]
        assert lazy == [
            {
                "source_file": "runtime/services.py",
                "from_module": "ctypes",
                "imported_names": ["ctypes"],
                "kind": "lazy-in-trim_process_memory",
            }
        ]

    def test_graph_includes_stdlib_third_party_and_pipeline_imports(self, current_graph: dict[str, Any]) -> None:
        modules = {edge["from_module"] for edge in current_graph["edges"]}
        assert {"sys", "sqlalchemy", "pipeline.infra.db"} <= modules
