"""Contrato HTTP de desactivar/reactivar cuentas (RF-ADM-05)."""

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
from rag.api.passwords import hash_password
from rag.api.routes.auth import router as auth_router

_PASSWORD = "credencial-sintetica-estado"
_ROLES = {"admin": "admin", "user": "user"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class _StatusAPI:
    client: httpx.AsyncClient
    sessions: async_sessionmaker[AsyncSession]

    def token_for(self, ident: str) -> str:
        return create_access_token(ident, f"{ident}@example.test", _ROLES[ident])

    async def set_status(self, actor: str | None, target: str, is_active: bool) -> httpx.Response:
        headers = {}
        if actor is not None:
            headers["Authorization"] = f"Bearer {self.token_for(actor)}"
        return await self.client.patch(
            f"/api/admin/users/{target}/status", json={"isActive": is_active}, headers=headers
        )

    async def me(self, token: str) -> httpx.Response:
        return await self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    async def login(self, ident: str, password: str) -> httpx.Response:
        return await self.client.post(
            "/api/auth/login", json={"email": f"{ident}@example.test", "password": password}
        )

    async def is_active(self, ident: str) -> bool:
        async with self.sessions() as session:
            user = await session.get(User, ident)
            assert user is not None
            return user.is_active


@pytest.fixture
async def status_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_StatusAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", "synthetic-status-secret")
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
            yield _StatusAPI(client, sessions)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_deactivate_invalidates_the_current_session_immediately(
    status_api: _StatusAPI,
) -> None:
    token_before = status_api.token_for("user")
    assert (await status_api.me(token_before)).status_code == 200

    response = await status_api.set_status("admin", "user", False)
    assert response.status_code == 200
    assert response.json()["isActive"] is False
    assert await status_api.is_active("user") is False

    assert (await status_api.me(token_before)).status_code == 401
    assert (await status_api.login("user", _PASSWORD)).status_code == 401


@pytest.mark.anyio
async def test_reactivate_allows_login_but_not_the_pre_deactivation_token(
    status_api: _StatusAPI,
) -> None:
    token_before = status_api.token_for("user")
    await status_api.set_status("admin", "user", False)

    response = await status_api.set_status("admin", "user", True)
    assert response.status_code == 200
    assert response.json()["isActive"] is True
    assert await status_api.is_active("user") is True

    login_response = await status_api.login("user", _PASSWORD)
    assert login_response.status_code == 200
    new_token = login_response.json()["access_token"]
    assert (await status_api.me(new_token)).status_code == 200
    # El token emitido ANTES de desactivar sigue sin servir: la reactivación
    # no vuelve a rotar session_version, así que su "sv" quedó obsoleto.
    assert (await status_api.me(token_before)).status_code == 401


@pytest.mark.anyio
async def test_admin_cannot_deactivate_its_own_account(status_api: _StatusAPI) -> None:
    response = await status_api.set_status("admin", "admin", False)
    assert response.status_code == 409
    assert await status_api.is_active("admin") is True


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("actor", "target", "code"),
    [(None, "user", 401), ("user", "user", 403), ("admin", "missing", 404)],
)
async def test_status_preserves_other_rejections(
    status_api: _StatusAPI, actor: str | None, target: str, code: int
) -> None:
    assert (await status_api.set_status(actor, target, False)).status_code == code
