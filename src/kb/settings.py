"""Configuration from the environment or .env. Never log secrets."""

from __future__ import annotations

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Collector account. Optional here so that the API can start without them; the worker and the
    # CLI call require_collector_credentials().
    kickbase_email: str = ""
    kickbase_password: SecretStr = SecretStr("")
    kickbase_league_id: str = ""
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "kickbase"
    postgres_user: str = "kickbase"
    postgres_password: SecretStr = SecretStr("")
    dry_run: bool = True
    tz: str = "Europe/Berlin"

    # Web login (all optional: without them the login endpoint answers 503, collector keeps running)
    app_session_secret: SecretStr = SecretStr("")
    app_encryption_key: SecretStr = SecretStr("")  # Fernet key for stored Kickbase credentials
    app_allowed_manager_ids: str = ""  # comma separated Kickbase user ids that may log in
    app_cookie_secure: bool = True
    kickbase_base_url: str = "https://api.kickbase.com"

    def require_collector_credentials(self) -> None:
        if not (
            self.kickbase_email
            and self.kickbase_password.get_secret_value()
            and self.kickbase_league_id
        ):
            raise RuntimeError(
                "KICKBASE_EMAIL, KICKBASE_PASSWORD and KICKBASE_LEAGUE_ID must be set"
            )

    @property
    def allowed_manager_ids(self) -> set[str]:
        return {x.strip() for x in self.app_allowed_manager_ids.split(",") if x.strip()}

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
