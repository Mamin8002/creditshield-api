from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from portal.models import Base


DEFAULT_DATABASE_URL = "sqlite:///./data/creditshield.db"


def get_database_url() -> str:
    return os.environ.get("CREDITSHIELD_DATABASE_URL", DEFAULT_DATABASE_URL).strip()


def create_database_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_database_url()
    connect_args: dict[str, object] = {}
    engine_options: dict[str, object] = {"pool_pre_ping": True}

    if url.startswith("sqlite:"):
        connect_args["check_same_thread"] = False
        if url in {"sqlite://", "sqlite:///:memory:"}:
            engine_options["poolclass"] = StaticPool
        elif url.startswith("sqlite:///./"):
            db_path = Path(url.removeprefix("sqlite:///./").split("?", 1)[0])
            db_path.parent.mkdir(parents=True, exist_ok=True)
        engine_options["connect_args"] = connect_args

    engine = create_engine(url, **engine_options)

    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: object, _record: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def initialize_local_schema(engine: Engine) -> None:
    """Apply Alembic migrations automatically for local SQLite development."""
    auto_create = os.environ.get("CREDITSHIELD_AUTO_CREATE_DB", "").strip().lower()
    if engine.dialect.name == "sqlite" and engine.url.database not in {None, ":memory:"}:
        from alembic import command
        from alembic.config import Config

        project_root = Path(__file__).resolve().parents[1]
        config = Config(str(project_root / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", get_database_url().replace("%", "%%"))
        command.upgrade(config, "head")
    elif engine.dialect.name == "sqlite" or auto_create in {"1", "true", "yes"}:
        Base.metadata.create_all(engine)
