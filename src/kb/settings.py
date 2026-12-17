"""Configuration from the environment or .env. Never log secrets."""

from __future__ import annotations

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    kickbase_email: str
    kickbase_password: SecretStr
    kickbase_league_id: str
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "kickbase"
    postgres_user: str = "kickbase"
    postgres_password: SecretStr = SecretStr("")
    dry_run: bool = True
    tz: str = "Europe/Berlin"

    @property
    def sqlalchemy_url(self):
        from sqlalchemy.engine import URL

        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


def load_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
