from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_init_lock = threading.RLock()


def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def _build_engine(url: str) -> Engine:
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        # SQLite is for local dev only; the container default is Postgres.
        kwargs["connect_args"] = {"check_same_thread": False}
        engine = create_engine(url, **kwargs)
        event.listen(engine, "connect", _set_sqlite_pragmas)
        return engine
    kwargs["pool_recycle"] = 1800
    return create_engine(url, **kwargs)


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        with _init_lock:
            if _engine is None:
                _engine = _build_engine(settings.database_url)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        with _init_lock:
            if _session_factory is None:
                _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    return _session_factory


def get_db() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def alembic_config() -> Config:
    ini = Path(os.environ.get("MUSTER_ALEMBIC_CONFIG", "alembic.ini")).resolve()
    if not ini.exists():
        raise RuntimeError(
            f"alembic config not found at {ini}; run from the repository root "
            "or set MUSTER_ALEMBIC_CONFIG"
        )
    config = Config(str(ini))
    # ConfigParser interpolation: a password containing % must be escaped.
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    config.set_main_option("script_location", str(ini.parent / "migrations"))
    # The app has configured logging already; migrations/env.py must keep it.
    config.attributes["configure_logger"] = False
    return config


def init_db() -> None:
    """Bring the schema to head, unless this deployment migrates out of band."""
    if not settings.run_migrations:
        return
    command.upgrade(alembic_config(), "head")


def head_revision() -> str | None:
    """Alembic revision the code expects."""
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def schema_revision() -> str | None:
    """Revision recorded in the database, or None when it is not migrated."""
    try:
        with get_engine().connect() as conn:
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:
        return None
