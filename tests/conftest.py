"""Derive the admin URL for the DB-backed tests from the local .env if not set explicitly."""

import os

from kb.settings import load_settings


def pytest_configure(config):
    if os.environ.get("KB_TEST_PG_ADMIN_URL") or os.environ.get("KB_TEST_NO_DB"):
        return
    try:
        s = load_settings()
        if s.postgres_password.get_secret_value():
            os.environ["KB_TEST_PG_ADMIN_URL"] = s.sqlalchemy_url.set(
                database="postgres"
            ).render_as_string(hide_password=False)
    except Exception as exc:  # noqa: BLE001 - tests simply get skipped
        print(f"DB tests disabled: {exc}")
