"""Contrato HTTP de restablecimiento administrativo con usuarios sintéticos."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from unittest.mock import AsyncMock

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

_CURRENT = "credencial-sintetica-anterior"
_REPLACEMENT = "credencial-sintetica-nueva"
# "super-admin" queda retirado (rag/docs/REQUIREMENTS.md §8, RNF-ADM-03): una
# sola cuenta "admin"; el panel solo actúa sobre cuentas "user".
# "admin_target" es una segunda fila con rol "admin" (p. ej. un residuo de
# una instalación anterior), para comprobar que el endpoint rechaza CUALQUIER
# objetivo no "user", no solo la cuenta del propio actor.
_ROLES = {
    "user": "user",
    "admin": "admin",
    "admin_target": "admin",
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
def password_hashes() -> tuple[str, str]:
    return hash_password(_CURRENT), hash_password(_REPLACEMENT)


@dataclass
class _PasswordAPI:
    client: httpx.AsyncClient
    sessions: async_sessionmaker[AsyncSession]
    hash_replacement: AsyncMock
    commit: AsyncMock

    async def reset(self, actor: str | None, target: str) -> httpx.Response:
        headers = {}
        if actor is not None:
            token = create_access_token(actor, f"{actor}@example.test", _ROLES[actor])
            headers["Authorization"] = f"Bearer {token}"
        return await self.client.patch(
            f"/api/admin/users/{target}/password", json={"password": _REPLACEMENT}, headers=headers
        )

    async def stored_hash(self, target: str) -> str:
        async with self.sessions() as session:
            user = await session.get(User, target)
            assert user is not None
            return user.password_hash

    async def login(self, target: str, password: str) -> httpx.Response:
        return await self.client.post(
            "/api/auth/login", json={"email": f"{target}@example.test", "password": password}
        )


@pytest.fixture
async def password_api(
    monkeypatch: pytest.MonkeyPatch, password_hashes: tuple[str, str]
) -> AsyncIterator[_PasswordAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", "synthetic-password-authorization-secret")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as seed:
            seed.add_all(
                User(
                    id=ident,
                    email=f"{ident}@example.test",
                    role=role,
                    password_hash=password_hashes[0],
                )
                for ident, role in _ROLES.items()
            )
            await seed.commit()

        hash_replacement = AsyncMock(return_value=password_hashes[1])
        commit = AsyncMock()
        monkeypatch.setattr(admin_module, "hash_password_async", hash_replacement)

        async def session_override() -> AsyncIterator[AsyncSession]:
            async with sessions() as session:
                commit.side_effect = session.commit
                session.commit = commit
                yield session

        app = FastAPI()
        app.include_router(admin_module.router)
        app.include_router(auth_router)
        app.dependency_overrides[get_session] = session_override
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test.invalid"
        ) as client:
            yield _PasswordAPI(client, sessions, hash_replacement, commit)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_admin_cannot_reset_another_admin_password(
    password_api: _PasswordAPI, password_hashes: tuple[str, str]
) -> None:
    """RF-ADM-04 — el panel solo actúa sobre cuentas 'user'; una cuenta admin
    (la propia u otra) se excluye, aunque no sea el mismo actor."""
    response = await password_api.reset("admin", "admin_target")

    assert response.status_code == 403
    password_api.hash_replacement.assert_not_awaited()
    password_api.commit.assert_not_awaited()
    assert await password_api.stored_hash("admin_target") == password_hashes[0]
    assert (await password_api.login("admin_target", _CURRENT)).status_code == 200


@pytest.mark.anyio
async def test_admin_cannot_reset_own_password_from_panel(
    password_api: _PasswordAPI, password_hashes: tuple[str, str]
) -> None:
    """Restablecer la contraseña de la propia cuenta admin se hace con el
    comando de consola `create-admin` (RNF-ADM-05), no desde el panel."""
    response = await password_api.reset("admin", "admin")

    assert response.status_code == 403
    password_api.hash_replacement.assert_not_awaited()
    password_api.commit.assert_not_awaited()
    assert await password_api.stored_hash("admin") == password_hashes[0]


@pytest.mark.anyio
async def test_allowed_reset_preserves_the_password_and_login_contract(
    password_api: _PasswordAPI, password_hashes: tuple[str, str]
) -> None:
    response = await password_api.reset("admin", "user")

    assert response.status_code == 204
    assert response.content == b""
    password_api.hash_replacement.assert_awaited_once_with(_REPLACEMENT)
    password_api.commit.assert_awaited_once()
    assert await password_api.stored_hash("user") == password_hashes[1]
    assert (await password_api.login("user", _REPLACEMENT)).status_code == 200
    assert (await password_api.login("user", _CURRENT)).status_code == 401


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("actor", "target", "code"),
    [(None, "user", 401), ("user", "user", 403), ("admin", "missing", 404)],
)
async def test_reset_preserves_other_rejections(
    password_api: _PasswordAPI, actor: str | None, target: str, code: int
) -> None:
    assert (await password_api.reset(actor, target)).status_code == code
    password_api.hash_replacement.assert_not_awaited()
    password_api.commit.assert_not_awaited()
