"""Contrato HTTP del cierre de sesión con revocación en el servidor (RP-02)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from rag.api.database import get_session
from rag.api.models import Base, User
from rag.api.passwords import hash_password
from rag.api.routes.auth import router as auth_router

_PASSWORD = "credencial-sintetica-logout"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class _LogoutAPI:
    client: httpx.AsyncClient

    async def login(self, ident: str) -> str:
        response = await self.client.post(
            "/api/auth/login",
            json={"email": f"{ident}@example.test", "password": _PASSWORD},
        )
        assert response.status_code == 200
        return response.json()["access_token"]

    async def logout(self, token: str | None) -> httpx.Response:
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        return await self.client.post("/api/auth/logout", headers=headers)

    async def me(self, token: str) -> httpx.Response:
        return await self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
async def logout_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_LogoutAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", "synthetic-logout-secret-of-at-least-32-bytes")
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
                for ident, role in (("ana", "user"), ("beto", "user"), ("admin", "admin"))
            )
            await seed.commit()

        async def session_override() -> AsyncIterator[AsyncSession]:
            async with sessions() as session:
                yield session

        app = FastAPI()
        app.include_router(auth_router)
        app.dependency_overrides[get_session] = session_override
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test.invalid"
        ) as client:
            yield _LogoutAPI(client)
    finally:
        await engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("ident", ["ana", "admin"])
async def test_logout_revokes_the_token_used(logout_api: _LogoutAPI, ident: str) -> None:
    token = await logout_api.login(ident)
    assert (await logout_api.me(token)).status_code == 200

    response = await logout_api.logout(token)

    assert response.status_code == 204
    assert (await logout_api.me(token)).status_code == 401
    assert (await logout_api.logout(token)).status_code == 401


@pytest.mark.anyio
async def test_logout_closes_other_sessions_of_the_same_account(logout_api: _LogoutAPI) -> None:
    first = await logout_api.login("ana")
    second = await logout_api.login("ana")

    assert (await logout_api.logout(first)).status_code == 204

    assert (await logout_api.me(second)).status_code == 401
    fresh = await logout_api.login("ana")
    assert (await logout_api.me(fresh)).status_code == 200


@pytest.mark.anyio
async def test_logout_does_not_touch_other_accounts(logout_api: _LogoutAPI) -> None:
    ana = await logout_api.login("ana")
    beto = await logout_api.login("beto")

    assert (await logout_api.logout(ana)).status_code == 204

    assert (await logout_api.me(beto)).status_code == 200


@pytest.mark.anyio
async def test_logout_requires_authentication(logout_api: _LogoutAPI) -> None:
    assert (await logout_api.logout(None)).status_code == 401
    assert (await logout_api.logout("no-es-un-jwt")).status_code == 401
