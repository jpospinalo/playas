"""Motor SQLAlchemy async y helper de sesión para el backend RAG."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy import Connection, inspect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from rag.config import DATABASE_URL as _DATABASE_URL

_connect_args = {"check_same_thread": False} if "sqlite" in _DATABASE_URL else {}

engine = create_async_engine(_DATABASE_URL, echo=False, connect_args=_connect_args)

async_session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session


def _ensure_session_version(connection: Connection) -> None:
    if any(
        column["name"] == "session_version" for column in inspect(connection).get_columns("users")
    ):
        return
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version VARCHAR(36)"
        )
    else:
        connection.exec_driver_sql("ALTER TABLE users ADD COLUMN session_version VARCHAR(36)")


async def init_db() -> None:
    from rag.api.models import Base

    async with engine.begin() as conn:
        if conn.dialect.name == "sqlite":
            # Serializa la inspección y el DDL al arrancar sobre un archivo existente.
            await conn.exec_driver_sql("BEGIN IMMEDIATE")
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_session_version)
