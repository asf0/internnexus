"""
Import Chain Regression Tests

These tests validate that the import structure of the backend remains intact.
They catch issues like:
- Broken import chains after refactoring
- Circular dependencies
- Missing sys.path configuration
- Module initialization order problems

Run these tests:
    pytest backend/tests/test_import_chains.py -v

Or as part of the full suite:
    pytest backend/tests/ -v
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

# Project root for path calculations
PROJECT_ROOT = Path(__file__).parent.parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"


class TestDirectImports:
    """Test that all major modules can be imported directly."""

    def test_app_is_a_packaged_module(self):
        """Keep console-script targets discoverable by setuptools packages.find."""
        sys.path.insert(0, str(BACKEND_DIR))
        import app

        assert app.__file__ is not None
        assert Path(app.__file__).name == "__init__.py"

    def test_import_app_package(self):
        """Verify the main app package imports cleanly."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app import main

        assert main is not None
        assert hasattr(main, "app")

    def test_import_services(self):
        """Verify all service modules import cleanly."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app.services.users.query_embedding import QueryEmbeddingService
        from app.services.jobs.search import JobSearchService
        from app.services.jobs.location import LocationService

        assert QueryEmbeddingService is not None
        assert JobSearchService is not None
        assert LocationService is not None

    def test_import_api_modules(self):
        """Verify all API modules import cleanly."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app.api import auth, jobs, matching, users

        assert auth is not None
        assert jobs is not None
        assert matching is not None
        assert users is not None

    def test_import_schemas(self):
        """Verify the contract layer imports cleanly and does not depend on app.api."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app.schemas import admin, jobs, mappers, matching, users

        assert admin is not None
        assert jobs is not None
        assert mappers is not None
        assert matching is not None
        assert users is not None

    def test_import_repositories(self):
        """Verify repository modules import cleanly."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app.repositories import base, job, user, account

        assert base is not None
        assert job is not None
        assert user is not None
        assert account is not None

    def test_import_models(self):
        """Verify models import cleanly."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app import models

        assert models is not None

    def test_import_config(self):
        """Verify config can be imported without side effects."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app.infra import config

        assert config is not None
        assert hasattr(config, "get_settings")

    def test_import_db(self):
        """Verify database module imports cleanly."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app.infra import db

        assert db is not None

    def test_import_infra(self):
        """Verify infrastructure helpers import cleanly."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app.infra.url import add_utm_params

        assert add_utm_params is not None

    def test_env_file_anchor_is_repo_root(self):
        """Settings must read the repo-root .env, not backend/.env."""
        sys.path.insert(0, str(BACKEND_DIR))
        from app.infra.paths import ENV_FILE, REPO_ROOT

        assert REPO_ROOT == BACKEND_DIR.parent
        assert ENV_FILE == REPO_ROOT / ".env"

    @pytest.mark.parametrize(
        ("tree", "anchor"),
        [("app", "app/infra/paths.py"), ("tests", "tests/paths.py")],
    )
    def test_only_the_paths_module_resolves_from_dunder_file(self, tree: str, anchor: str):
        """
        Depth expressions like Path(__file__).parents[2] break *silently* on a move.

        This bit twice during the restructure: app/config.py repointed the .env at
        backend/.env when it moved into app/infra/ (every setting silently fell back
        to its default), and the migration tests looked for alembic/versions/ under
        tests/ once they moved a directory deeper.
        """
        offenders = [
            f"{path.relative_to(BACKEND_DIR)}:{lineno}"
            for path in (BACKEND_DIR / tree).rglob("*.py")
            for lineno, line in enumerate(path.read_text().splitlines(), start=1)
            if "__file__" in line
            and path.name != "paths.py"
            and path.name != Path(__file__).name
        ]
        assert not offenders, f"resolve paths via {anchor}, not __file__: {offenders}"


class TestNoCircularImports:
    """Detect circular import issues."""

    def test_main_app_no_circular_imports(self):
        """
        Import main app in a subprocess and fail on real import errors.
        """
        code = """
import sys
import traceback
sys.path.insert(0, 'backend')
try:
    import app.main
    print("SUCCESS: No circular imports detected")
except Exception as exc:
    traceback.print_exc()
    print(f"FAILURE: Import failed: {exc}")
    sys.exit(1)
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, cwd=PROJECT_ROOT
        )

        assert result.returncode == 0, f"Import failure detected: {result.stdout}{result.stderr}"

    def test_services_no_circular_imports(self):
        """Check services import cleanly in a subprocess."""
        code = """
import sys
import traceback
sys.path.insert(0, 'backend')
try:
    from app.services.users import query_embedding
    from app.services.jobs import search
    print("SUCCESS: No circular imports in services")
except Exception as exc:
    traceback.print_exc()
    print(f"FAILURE: Import failed in services: {exc}")
    sys.exit(1)
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, cwd=PROJECT_ROOT
        )

        assert result.returncode == 0, f"Import failure in services: {result.stdout}{result.stderr}"


class TestEntryPoints:
    """Validate that all entry points can import cleanly."""

    def test_main_module_execution(self):
        """Verify python -m app invokes uvicorn.run with app.main:app cleanly."""
        code = """
import runpy
import sys
import uvicorn

calls = []

def fake_run(*args, **kwargs):
    calls.append((args, kwargs))

uvicorn.run = fake_run
runpy.run_module("app", run_name="__main__")
assert len(calls) == 1, f"expected 1 uvicorn.run call, got {calls!r}"
assert calls[0][0] == ("app.main:app",), f"unexpected target: {calls[0][0]!r}"
"""
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=BACKEND_DIR,
            timeout=15,
        )

        assert result.returncode == 0, f"python -m app failed: {result.stdout}{result.stderr}"


def _is_app_api_module(module_name: str | None) -> bool:
    return module_name == "app.api" or (
        module_name is not None and module_name.startswith("app.api.")
    )


def _find_api_imports(source: str, module_rel_path: Path) -> list[int]:
    """Return 1-based line numbers of any absolute or relative import of ``app.api``."""
    tree = ast.parse(source, filename=str(module_rel_path))
    package_parts = module_rel_path.parent.parts
    lines: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(_is_app_api_module(alias.name) for alias in node.names):
                lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if _is_app_api_module(node.module):
                    lines.append(node.lineno)
                elif node.module == "app" and any(alias.name == "api" for alias in node.names):
                    lines.append(node.lineno)
            else:
                up = node.level - 1
                if up > len(package_parts):
                    continue
                base = package_parts[: len(package_parts) - up] if up else package_parts
                target_parts = (*base, *node.module.split(".")) if node.module else base
                resolved = ".".join(target_parts)
                if _is_app_api_module(resolved):
                    lines.append(node.lineno)
                elif resolved == "app" and any(alias.name == "api" for alias in node.names):
                    lines.append(node.lineno)

    return sorted(lines)


class TestLayering:
    """Dependencies point one way: api -> services -> {repositories, schemas, infra}."""

    @pytest.mark.parametrize("layer", ["services", "repositories", "schemas", "infra"])
    def test_lower_layers_never_import_the_api_layer(self, layer: str):
        """
        The transport layer is the top of the stack; nothing below it may import it.

        This regressed once already: services/match_cache.py and services/job_search.py
        imported app.api.schemas and app.api.mappers because response contracts had no
        home outside app/api/. They now live in app/schemas/.
        """
        layer_dir = BACKEND_DIR / "app" / layer
        offenders = [
            f"{path.relative_to(BACKEND_DIR)}:{lineno}"
            for path in layer_dir.rglob("*.py")
            for lineno in _find_api_imports(path.read_text(), path.relative_to(BACKEND_DIR))
        ]
        assert not offenders, f"app/{layer}/ must not import app.api: {offenders}"

    def test_layering_detector_catches_indented_and_relative_imports(self):
        source = (
            "from typing import TYPE_CHECKING\n"
            "from app.schemas.jobs import JobListResponse\n"
            "from ..api import jobs\n"
            "from .. import api\n"
            "if TYPE_CHECKING:\n"
            "    from app.api.jobs import list_jobs\n"
            "def f():\n"
            "    import app.api.auth\n"
            "    from app import api as api_pkg\n"
            "    # from app.api.jobs import ignored_comment\n"
            "    s = 'from app.api.jobs import ignored_string'\n"
            "    return s\n"
        )
        assert _find_api_imports(source, Path("app/services/example.py")) == [3, 4, 6, 8, 9]
        nested = "from ...api.jobs import router\nfrom ..api import not_app_api\n"
        assert _find_api_imports(nested, Path("app/services/jobs/example.py")) == [1]


if __name__ == "__main__":
    # Allow running tests directly
    pytest.main([__file__, "-v"])


def test_backend_has_no_pipeline_or_shared_imports():
    forbidden = ("from pipeline", "import pipeline", "internnexus_shared")
    backend_dir = PROJECT_ROOT / "backend" / "app"
    offenders = []
    for path in backend_dir.rglob("*.py"):
        content = path.read_text()
        for token in forbidden:
            if token in content:
                offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {token}")
    assert offenders == []


def test_core_has_no_backend_or_pipeline_imports():
    """Core package must never import from backend or pipeline."""
    core_dir = PROJECT_ROOT / "packages" / "internnexus-core" / "internnexus_core"
    if not core_dir.exists():
        return
    forbidden = ("from app", "import app", "from pipeline", "import pipeline", "from backend", "import backend")
    offenders = []
    for path in core_dir.rglob("*.py"):
        content = path.read_text()
        for token in forbidden:
            if token in content:
                offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {token}")
    assert offenders == []
