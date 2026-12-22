"""Isolated SQLAlchemy tests. SQLite cannot exercise PostgreSQL row locking."""
from contextlib import contextmanager
from unittest.mock import AsyncMock

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.db.base import Base


@compiles(JSONB, "sqlite")
def sqlite_json(element, compiler, **kwargs):
    return "JSON"


@contextmanager
def memory_session():
    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(engine)
        with Session(engine, expire_on_commit=False, autoflush=False) as session:
            adapter = AsyncMock()
            adapter.add = session.add
            for name in ("execute", "flush", "rollback", "commit"):
                setattr(adapter, name, AsyncMock(side_effect=getattr(session, name)))
            yield adapter
    finally:
        engine.dispose()
