import importlib.util
from collections.abc import Callable, Iterator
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

            http.get.side_effect = get
            return http

        yield install
