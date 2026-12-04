"""Transacción de alta/sustitución/reset del comando de consola create-admin
(RNF-ADM-05, rag/docs/REQUIREMENTS.md §8.3): nunca deja cero ni dos admins
activos."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from rag.api.models import Base, User
from rag.api.passwords import verify_password
from scripts.create_admin import create_or_replace_admin

_NEW_PASSWORD = "credencial-sintetica-admin-nueva"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def _admins(session: AsyncSession) -> list[User]:
    return list((await session.execute(select(User).where(User.role == "admin"))).scalars().all())


@pytest.mark.anyio
async def test_creates_the_first_admin_when_no_user_and_no_admin_exist(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with sessions() as session:
        outcome = await create_or_replace_admin(session, "nuevo-admin@example.test", _NEW_PASSWORD)
        assert outcome == "created"

    async with sessions() as session:
        admins = await _admins(session)
        assert len(admins) == 1
        assert admins[0].email == "nuevo-admin@example.test"
        assert admins[0].is_active is True
        assert verify_password(_NEW_PASSWORD, admins[0].password_hash)


@pytest.mark.anyio
async def test_promotes_an_existing_user_and_demotes_the_previous_admin(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with sessions() as session:
        session.add(
            User(
                id="old-admin",
                email="old-admin@example.test",
                role="admin",
                password_hash="x",
                session_version="sv-old",
            )
        )
        session.add(
            User(
                id="future-admin",
                email="future-admin@example.test",
                role="user",
                password_hash="y",
                is_active=False,
            )
        )
        await session.commit()

    async with sessions() as session:
        outcome = await create_or_replace_admin(session, "future-admin@example.test", _NEW_PASSWORD)
        assert outcome == "promoted"

    async with sessions() as session:
        admins = await _admins(session)
        # Nunca cero ni dos admins activos: exactamente una fila "admin".
        assert len(admins) == 1
        assert admins[0].id == "future-admin"
        assert admins[0].is_active is True
        assert verify_password(_NEW_PASSWORD, admins[0].password_hash)

        previous = await session.get(User, "old-admin")
        assert previous is not None
        assert previous.role == "user"
        assert previous.session_version != "sv-old"


@pytest.mark.anyio
async def test_resets_the_password_of_the_current_admin_without_demoting_anyone(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with sessions() as session:
        session.add(
            User(
                id="current-admin",
                email="current-admin@example.test",
                role="admin",
                password_hash="x",
                session_version="sv-old",
            )
        )
        await session.commit()

    async with sessions() as session:
        outcome = await create_or_replace_admin(
            session, "CURRENT-ADMIN@example.test", _NEW_PASSWORD
        )
        assert outcome == "password_reset"

    async with sessions() as session:
        admins = await _admins(session)
        assert len(admins) == 1
        assert admins[0].id == "current-admin"
        assert verify_password(_NEW_PASSWORD, admins[0].password_hash)
        assert admins[0].session_version != "sv-old"


@pytest.mark.anyio
async def test_creates_a_new_admin_account_and_demotes_the_previous_one(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Email que no coincide con ningún usuario existente, y SÍ había un
    admin distinto: se crea una cuenta nueva y se degrada a la anterior."""
    async with sessions() as session:
        session.add(
            User(
                id="old-admin",
                email="old-admin@example.test",
                role="admin",
                password_hash="x",
            )
        )
        await session.commit()

    async with sessions() as session:
        outcome = await create_or_replace_admin(session, "brand-new@example.test", _NEW_PASSWORD)
        assert outcome == "created"

    async with sessions() as session:
        admins = await _admins(session)
        assert len(admins) == 1
        assert admins[0].email == "brand-new@example.test"
        previous = await session.get(User, "old-admin")
        assert previous is not None
        assert previous.role == "user"
