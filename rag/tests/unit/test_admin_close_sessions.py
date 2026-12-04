"""Contrato HTTP de cerrar sesiones sin cambiar la contraseña (RF-ADM-07)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import rag.api.routes.admin as admin_module
from rag.api.auth import create_access_token
from rag.api.database import get_session
from rag.api.models import Base, User
from rag.api.passwords import hash_password, verify_password
from rag.api.routes.auth import router as auth_router

_PASSWORD = "credencial-sintetica-cierre"
_ROLES = {"admin": "admin", "user": "user"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class _CloseSessionsAPI:
    client: httpx.AsyncClient
    sessions: async_sessionmaker[AsyncSession]

    def token_for(self, ident: str) -> str:
        return create_access_token(ident, f"{ident}@example.test", _ROLES[ident])

    async def close(self, actor: str | None, target: str) -> httpx.Response:
        headers = {}
        if actor is not None:
            headers["Authorization"] = f"Bearer {self.token_for(actor)}"
        return await self.client.post(f"/api/admin/users/{target}/close-sessions", headers=headers)

    async def me(self, token: str) -> httpx.Response:
        return await self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    async def stored_hash(self, ident: str) -> str:
        async with self.sessions() as session:
            user = await session.get(User, ident)
            assert user is not None
            return user.password_hash


@pytest.fixture
async def close_sessions_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_CloseSessionsAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", "synthetic-close-sessions-secret")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        password_hash = hash_password(_PASSWORD)
        async with sessions() as seed:
            seed.add_all(
                User(
                    id=ident, email=f"{ident}@example.test", role=role, password_hash=password_hash
                )
                for ident, role in _ROLES.items()
            )
            await seed.commit()

        async def session_override() -> AsyncIterator[AsyncSession]:
            async with sessions() as session:
                yield session

        app = FastAPI()
        app.include_router(admin_module.router)
        app.include_router(auth_router)
        app.dependency_overrides[get_session] = session_override
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test.invalid"
        ) as client:
            yield _CloseSessionsAPI(client, sessions)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_close_sessions_invalidates_tokens_without_touching_the_password(
    close_sessions_api: _CloseSessionsAPI,
) -> None:
    token_before = close_sessions_api.token_for("user")
    hash_before = await close_sessions_api.stored_hash("user")
    assert (await close_sessions_api.me(token_before)).status_code == 200

    response = await close_sessions_api.close("admin", "user")
    assert response.status_code == 204
    assert response.content == b""

    assert (await close_sessions_api.me(token_before)).status_code == 401
    hash_after = await close_sessions_api.stored_hash("user")
    assert hash_after == hash_before
    assert verify_password(_PASSWORD, hash_after)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("actor", "target", "code"),
    [
        (None, "user", 401),
        ("user", "user", 403),
        ("admin", "missing", 404),
        ("admin", "admin", 409),
    ],
)
async def test_close_sessions_preserves_other_rejections(
    close_sessions_api: _CloseSessionsAPI, actor: str | None, target: str, code: int
) -> None:
    assert (await close_sessions_api.close(actor, target)).status_code == code
