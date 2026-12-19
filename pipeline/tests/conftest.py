import importlib.util
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--generate-import-graph",
        action="store_true",
        default=False,
        help="Regenerate the runtime import graph fixture",
    )
    parser.addoption(
        "--generate-location-fixture",
        action="store_true",
        default=False,
        help="Regenerate the location normalisation golden fixture",
    )


def pytest_configure(config):
    if config.getoption("--generate-location-fixture"):
        mod_path = (
            Path(__file__).resolve().parent
            / "unit/stages/cleanup/location/test_normalize_golden.py"
        )
        spec = importlib.util.spec_from_file_location("_golden_gen", mod_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Could not load module spec from {mod_path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod._generate_fixture()
        pytest.exit(
            "Fixture generated. Run tests without --generate-location-fixture.",
            returncode=0,
        )


# -- Fake HTTP layer for ATS adapter tests: routes GETs by URL. --

#: route(url, params) -> (status, json payload)
Router = Callable[[str, dict[str, Any] | None], tuple[int, Any]]


@pytest.fixture
def fake_http() -> Iterator[Callable[[Router], MagicMock]]:
    """Patch the core httpx.Client; call the fixture with a router to install it."""
    with patch("internnexus_core.ats.httpx.Client") as client_class:
        http = MagicMock()
        client_class.return_value = http

        def install(router: Router) -> MagicMock:
            def get(url: str, params: dict[str, Any] | None = None) -> httpx.Response:
                status, payload = router(url, params)
                return httpx.Response(status_code=status, json=payload, request=httpx.Request("GET", url))

            def stream(method: str, url: str, params: dict[str, Any] | None = None, **_kwargs: Any):
                # The ATS client streams its GETs (size cap, deadline); same routing as ``get``.
                return nullcontext(get(url, params))

            http.get.side_effect = get
            http.stream.side_effect = stream
            return http

        yield install


class FakeLockConn:
    """AsyncConnection stand-in for advisory-lock tests; ``try_lock_result`` answers pg_try_advisory_lock."""

    def __init__(self, try_lock_result: bool = True):
        self.try_lock_result = try_lock_result
        self.executed: list[tuple[str, dict]] = []
        self.commits = 0
        self.closed = False

    async def execute(self, sql, params=None):
        text = str(sql)
        self.executed.append((text, params or {}))
        result = MagicMock()
        result.scalar.return_value = self.try_lock_result if "pg_try_advisory_lock" in text else None
        return result

    async def commit(self):
        self.commits += 1

    async def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def _free_advisory_locks():
    """Never touch a real database for the advisory locks; every try-lock succeeds."""

    async def connect():
        return FakeLockConn()

    engine = MagicMock()
    engine.connect = connect
    with patch("pipeline.runtime.sync_lock.async_engine", engine):
        yield


@pytest.fixture
def busy_run_lock():
    """Make pg_try_advisory_lock fail, as if another live process holds the run lock."""
    conns: list[FakeLockConn] = []

    async def connect():
        conns.append(FakeLockConn(try_lock_result=False))
        return conns[-1]

    engine = MagicMock()
    engine.connect = connect
    with patch("pipeline.runtime.sync_lock.async_engine", engine):
        yield conns
