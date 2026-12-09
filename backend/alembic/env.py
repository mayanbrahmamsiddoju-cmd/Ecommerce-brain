from logging.config import fileConfig

from sqlalchemy import create_engine, pool, text

from alembic import context
from app.config import database_url
from app.database.base import Base
from app.database.models import audit_event as audit_event
from app.database.models import canonical as canonical
from app.database.models import ingestion as ingestion
from app.database.models import lineage as lineage
from app.database.models import refresh_token as refresh_token
from app.database.models import user as user

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(
        database_url(), poolclass=pool.NullPool, connect_args={"connect_timeout": 3}
    )
    try:
        with engine.connect() as connection, connection.begin():
            # Serialize concurrent Alembic processes for this database.
            connection.execute(text("SELECT pg_advisory_xact_lock(478641273)"))
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
