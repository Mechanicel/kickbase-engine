from alembic import context
from sqlalchemy import create_engine

from kb.settings import load_settings
from kb.storage.models import Base

target_metadata = Base.metadata


def run_migrations_online() -> None:
    engine = create_engine(load_settings().sqlalchemy_url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
