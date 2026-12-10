"""Motor SQLAlchemy async y helper de sesión para el backend RAG."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from anyio import CancelScope
from sqlalchemy import Connection, inspect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from rag.config import DATABASE_URL as _DATABASE_URL

_connect_args = {"check_same_thread": False} if "sqlite" in _DATABASE_URL else {}

engine = create_async_engine(_DATABASE_URL, echo=False, connect_args=_connect_args)

async_session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def close_session(session: AsyncSession) -> None:
    # Own one close task until it finishes. AsyncSession.__aexit__ shields
    # its task but can leave that task running when this caller is cancelled.
    close_task = asyncio.create_task(session.close())
    cancellation: asyncio.CancelledError | None = None
    with CancelScope(shield=False) as close_scope:
        while not close_task.done():
            try:
                await asyncio.shield(close_task)
            except asyncio.CancelledError as exc:
                if cancellation is None:
                    cancellation = exc
                # Observe cancellation first, then shield the remaining drain
                # from AnyIO level cancellation. Task.cancel still reaches it.
                close_scope.shield = True
    # A close failure still propagates; cancellation is restored only after
    # a successful drain, including repeated cancellation during that wait.
    close_task.result()
    if cancellation is not None:
        raise cancellation


@asynccontextmanager
async def turn_session() -> AsyncGenerator[AsyncSession, None]:
    session = async_session_factory()
    try:
        yield session
    finally:
        await close_session(session)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session


def _ensure_user_columns(connection: Connection) -> None:
    columns = {column["name"] for column in inspect(connection).get_columns("users")}
    postgresql = connection.dialect.name == "postgresql"
    if "session_version" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version VARCHAR(36)"
            if postgresql
            else "ALTER TABLE users ADD COLUMN session_version VARCHAR(36)"
        )
    if "user_type" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS user_type VARCHAR"
            if postgresql
            else "ALTER TABLE users ADD COLUMN user_type VARCHAR"
        )
    if "is_active" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE"
            if postgresql
            else "ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1"
        )


def _ensure_assistant_reply_index(connection: Connection) -> None:
    columns = {column["name"] for column in inspect(connection).get_columns("messages")}
    if "reply_to_message_id" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS reply_to_message_id VARCHAR"
            if connection.dialect.name == "postgresql"
            else "ALTER TABLE messages ADD COLUMN reply_to_message_id VARCHAR"
        )
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_messages_reply_to ON messages (reply_to_message_id)"
    )


async def init_db() -> None:
    from rag.api.models import Base

    url = engine.url
    database = url.database
    if (
        url.get_backend_name() == "sqlite"
        and database
        and database != ":memory:"
        and "uri" not in url.query
    ):
        Path(database).parent.mkdir(parents=True, exist_ok=True)

    async with engine.begin() as conn:
        if conn.dialect.name == "sqlite":
            # Serializa la inspección y el DDL al arrancar sobre un archivo existente.
            await conn.exec_driver_sql("BEGIN IMMEDIATE")
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_user_columns)
        await conn.run_sync(_ensure_assistant_reply_index)
