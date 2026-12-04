"""Contrato HTTP del listado de usuarios: paginación, búsqueda y filtros (RF-ADM-02)."""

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

_ADMIN_TOKEN_IDENT = "admin-1"


@dataclass
class _UsersListAPI:
    client: httpx.AsyncClient

    async def list(self, **params: str | int) -> httpx.Response:
        token = create_access_token(_ADMIN_TOKEN_IDENT, "admin-1@example.test", "admin")
        return await self.client.get(
            "/api/admin/users", params=params, headers={"Authorization": f"Bearer {token}"}
        )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def users_list_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_UsersListAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", "synthetic-users-listing-secret")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as seed:
            seed.add(
                User(
                    id=_ADMIN_TOKEN_IDENT,
                    email="admin-1@example.test",
                    role="admin",
                    password_hash="x",
                )
            )
            seed.add_all(
                [
                    User(
                        id="u-maria",
                        email="maria.perez@example.test",
                        display_name="María Pérez",
                        role="user",
                        password_hash="x",
                        is_active=True,
                    ),
                    User(
                        id="u-jose",
                        email="jose@example.test",
                        display_name="José Gómez",
                        role="user",
                        password_hash="x",
                        is_active=False,
                    ),
                    User(
                        id="u-ana",
                        email="ana@example.test",
                        display_name="Ana Soto",
                        role="user",
                        password_hash="x",
                        is_active=True,
                    ),
                ]
            )
            await seed.commit()

        async def session_override() -> AsyncIterator[AsyncSession]:
            async with sessions() as session:
                yield session

        app = FastAPI()
        app.include_router(admin_module.router)
        app.dependency_overrides[get_session] = session_override
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test.invalid"
        ) as client:
            yield _UsersListAPI(client)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_search_is_case_and_accent_insensitive(users_list_api: _UsersListAPI) -> None:
    response = await users_list_api.list(q="MARIA PEREZ")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert [item["uid"] for item in body["items"]] == ["u-maria"]


@pytest.mark.anyio
async def test_search_matches_email_too(users_list_api: _UsersListAPI) -> None:
    response = await users_list_api.list(q="jose@example")
    assert response.status_code == 200
    assert [item["uid"] for item in response.json()["items"]] == ["u-jose"]


@pytest.mark.anyio
async def test_status_filter_active_and_inactive(users_list_api: _UsersListAPI) -> None:
    active = await users_list_api.list(status="active")
    inactive = await users_list_api.list(status="inactive")
    assert {item["uid"] for item in active.json()["items"]} == {"admin-1", "u-maria", "u-ana"}
    assert {item["uid"] for item in inactive.json()["items"]} == {"u-jose"}


@pytest.mark.anyio
async def test_role_filter(users_list_api: _UsersListAPI) -> None:
    response = await users_list_api.list(role="admin")
    assert [item["uid"] for item in response.json()["items"]] == [_ADMIN_TOKEN_IDENT]


@pytest.mark.anyio
async def test_pagination_is_stable_and_counts_the_filtered_total(
    users_list_api: _UsersListAPI,
) -> None:
    page1 = await users_list_api.list(role="user", page=1, page_size=2)
    page2 = await users_list_api.list(role="user", page=2, page_size=2)
    body1, body2 = page1.json(), page2.json()
    assert body1["total"] == body2["total"] == 3
    assert len(body1["items"]) == 2
    assert len(body2["items"]) == 1
    ids_page1 = {item["uid"] for item in body1["items"]}
    ids_page2 = {item["uid"] for item in body2["items"]}
    assert ids_page1.isdisjoint(ids_page2)
    assert ids_page1 | ids_page2 == {"u-maria", "u-jose", "u-ana"}


@pytest.mark.anyio
async def test_search_term_is_escaped_as_a_literal_not_a_wildcard(
    users_list_api: _UsersListAPI,
) -> None:
    """Un guion bajo en la búsqueda no debe comportarse como comodín de un
    carácter: ningún email de la base lo contiene, así que no hay resultados."""
    response = await users_list_api.list(q="maria_perez")
    assert response.json()["items"] == []
