from __future__ import annotations

import pytest
from sqlalchemy import make_url

from internnexus_core.config import PostgresSettingsMixin


def _settings(**overrides: object) -> PostgresSettingsMixin:
    values: dict[str, object] = dict(
        postgres_db="internnexus",
        postgres_user="app",
        postgres_password="plain",
        postgres_host="db",
        postgres_port=5432,
    )
    values.update(overrides)
    return PostgresSettingsMixin(**values)


def test_plain_credentials_render_the_same_url_as_before() -> None:
    assert _settings().resolved_database_url == "postgresql+asyncpg://app:plain@db:5432/internnexus"


@pytest.mark.parametrize("password", ["p@ss", "a:b", "x/y", "50%off", "q#frag", "sp ace", "evil@other-host:1/db?x=1"])
def test_special_characters_in_the_password_do_not_change_the_target(password: str) -> None:
    url = make_url(_settings(postgres_password=password).resolved_database_url)

    assert url.password == password
    assert (url.username, url.host, url.port, url.database) == ("app", "db", 5432, "internnexus")
    assert url.drivername == "postgresql+asyncpg"
