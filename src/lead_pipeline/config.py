from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg:///lead_pipeline"

    github_token: str | None = None
    github_locations: str = "Berlin,Munich,Hamburg"
    github_max_orgs: int = 40
    github_max_lookups: int = 25
    yc_region: str = "Europe"

    hubspot_token: str | None = None
    slack_webhook_url: str | None = None

    scoring_file: str = "scoring.yml"
    fuzzy_threshold: int = 90
    # Field values come from the first source in this list that has one.
    source_priority: list[str] = ["yc", "github"]

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, url: str) -> str:
        """Accept the plain postgresql:// URL that hosting providers hand out."""
        for prefix in ("postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
