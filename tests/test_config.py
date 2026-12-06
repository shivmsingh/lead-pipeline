import pytest

from lead_pipeline.config import Settings


@pytest.mark.parametrize(
    "given, expected",
    [
        ("postgresql://u:p@host/db?sslmode=require", "postgresql+psycopg://u:p@host/db?sslmode=require"),
        ("postgres://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
        ("postgresql+psycopg:///lead_pipeline", "postgresql+psycopg:///lead_pipeline"),
        ("sqlite://", "sqlite://"),
    ],
)
def test_database_url_always_uses_the_installed_driver(given, expected):
    assert Settings(_env_file=None, database_url=given).database_url == expected
