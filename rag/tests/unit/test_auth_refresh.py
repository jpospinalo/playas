"""Contrato de la vigencia corta con renovación y tope de sesión (RP-02)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import rag.api.auth as auth_module
from rag.api.auth import create_access_token
from rag.api.database import get_session
from rag.api.models import Base, User
from rag.api.passwords import hash_password
from rag.api.routes.auth import router as auth_router

_SECRET = "synthetic-refresh-secret-of-at-least-32-bytes"
_PASSWORD = "credencial-sintetica-refresh"
_SV = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _claims(token: str) -> dict:
    return jwt.decode(token, _SECRET, algorithms=["HS256"])


@dataclass
class _RefreshAPI:
    client: httpx.AsyncClient

    async def login(self, ident: str) -> str:
        response = await self.client.post(
            "/api/auth/login",
            json={"email": f"{ident}@example.test", "password": _PASSWORD},
        )
        assert response.status_code == 200
        return response.json()["access_token"]

    async def refresh(self, token: str) -> httpx.Response:
        return await self.client.post(
            "/api/auth/refresh", headers={"Authorization": f"Bearer {token}"}
        )

    async def logout(self, token: str) -> httpx.Response:
        return await self.client.post(
            "/api/auth/logout", headers={"Authorization": f"Bearer {token}"}
        )


@pytest.fixture
async def refresh_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_RefreshAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", _SECRET)
    monkeypatch.setattr(auth_module, "_EXPIRE_MINUTES", 60)
    monkeypatch.setattr(auth_module, "_SESSION_MAX_MINUTES", 7 * 24 * 60)
    monkeypatch.setattr(auth_module, "_ADMIN_SESSION_MAX_MINUTES", 8 * 60)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        password_hash = hash_password(_PASSWORD)
        async with sessions() as seed:
            seed.add_all(
                User(
                    id=ident,
                    email=f"{ident}@example.test",
                    role=role,
                    password_hash=password_hash,
                    session_version=_SV,
                )
                for ident, role in (("ana", "user"), ("admin", "admin"))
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
            yield _RefreshAPI(client)
    finally:
        await engine.dispose()


def _token(ident: str, role: str, *, logged_in_ago: timedelta) -> str:
    return create_access_token(
        ident,
        f"{ident}@example.test",
        role,
        _SV,
        auth_time=datetime.now(UTC) - logged_in_ago,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("ident", ["ana", "admin"])
async def test_login_issues_a_one_hour_token_with_auth_time(
    refresh_api: _RefreshAPI, ident: str
) -> None:
    claims = _claims(await refresh_api.login(ident))

    assert claims["exp"] - claims["iat"] == 60 * 60
    assert abs(claims["auth_time"] - claims["iat"]) <= 1


@pytest.mark.anyio
async def test_refresh_keeps_auth_time_and_session(refresh_api: _RefreshAPI) -> None:
    old = _token("ana", "user", logged_in_ago=timedelta(days=2))

    response = await refresh_api.refresh(old)

    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == "ana"
    assert body["role"] == "user"
    new_claims = _claims(body["access_token"])
    assert new_claims["auth_time"] == _claims(old)["auth_time"]
    assert new_claims["sv"] == _SV
    assert new_claims["exp"] - new_claims["iat"] == 60 * 60


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("ident", "role", "max_age"),
    [("ana", "user", timedelta(days=7)), ("admin", "admin", timedelta(hours=8))],
)
async def test_refresh_never_goes_past_the_session_cap(
    refresh_api: _RefreshAPI, ident: str, role: str, max_age: timedelta
) -> None:
    near_cap = _token(ident, role, logged_in_ago=max_age - timedelta(minutes=10))

    response = await refresh_api.refresh(near_cap)

    assert response.status_code == 200
    claims = _claims(response.json()["access_token"])
    assert claims["exp"] - claims["iat"] <= 10 * 60


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("ident", "role", "max_age"),
    [("ana", "user", timedelta(days=7)), ("admin", "admin", timedelta(hours=8))],
)
async def test_refresh_is_rejected_after_the_session_cap(
    refresh_api: _RefreshAPI, ident: str, role: str, max_age: timedelta
) -> None:
    # Token firmado a mano: create_access_token ya no emitiría uno vigente
    # pasado el tope, pero un token legado o un reloj adelantado sí podría.
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": ident,
            "email": f"{ident}@example.test",
            "role": role,
            "sv": _SV,
            "iat": now,
            "exp": now + timedelta(minutes=30),
            "auth_time": int((now - max_age - timedelta(minutes=1)).timestamp()),
        },
        _SECRET,
        algorithm="HS256",
    )

    assert (await refresh_api.refresh(token)).status_code == 401


@pytest.mark.anyio
async def test_legacy_token_without_auth_time_uses_iat(refresh_api: _RefreshAPI) -> None:
    now = datetime.now(UTC)
    legacy = jwt.encode(
        {
            "sub": "ana",
            "email": "ana@example.test",
            "role": "user",
            "sv": _SV,
            "iat": now - timedelta(days=1),
            "exp": now + timedelta(days=6),
        },
        _SECRET,
        algorithm="HS256",
    )

    response = await refresh_api.refresh(legacy)

    assert response.status_code == 200
    claims = _claims(response.json()["access_token"])
    assert claims["auth_time"] == int((now - timedelta(days=1)).timestamp())


@pytest.mark.anyio
async def test_expired_token_cannot_be_refreshed(refresh_api: _RefreshAPI) -> None:
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": "ana",
            "email": "ana@example.test",
            "role": "user",
            "sv": _SV,
            "iat": now - timedelta(hours=2),
            "exp": now - timedelta(hours=1),
            "auth_time": int((now - timedelta(hours=2)).timestamp()),
        },
        _SECRET,
        algorithm="HS256",
    )

    assert (await refresh_api.refresh(expired)).status_code == 401


@pytest.mark.anyio
async def test_refresh_does_not_survive_logout(refresh_api: _RefreshAPI) -> None:
    token = await refresh_api.login("ana")
    assert (await refresh_api.logout(token)).status_code == 204

    assert (await refresh_api.refresh(token)).status_code == 401
