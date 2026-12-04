"""Contrato HTTP de listar todas las conversaciones de un usuario (RF-ADM-08)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import rag.api.routes.admin as admin_module
from rag.api.auth import create_access_token
from rag.api.database import get_session
from rag.api.models import Base, Conversation, User
from rag.api.passwords import hash_password

_PASSWORD = "credencial-sintetica-conversaciones"
_ROLES = {"admin": "admin", "user": "user", "other": "user"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class _ConversationsAPI:
    client: httpx.AsyncClient
    sessions: async_sessionmaker[AsyncSession]

    def token_for(self, ident: str) -> str:
        return create_access_token(ident, f"{ident}@example.test", _ROLES[ident])

    async def list_conversations(
        self, actor: str | None, uid: str, page: int = 1, page_size: int = 20
    ) -> httpx.Response:
        headers = {}
        if actor is not None:
            headers["Authorization"] = f"Bearer {self.token_for(actor)}"
        return await self.client.get(
            f"/api/admin/users/{uid}/conversations",
            params={"page": page, "page_size": page_size},
            headers=headers,
        )


@pytest.fixture
async def conversations_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_ConversationsAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", "synthetic-conversations-secret")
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
        app.dependency_overrides[get_session] = session_override
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test.invalid"
        ) as client:
            yield _ConversationsAPI(client, sessions)
    finally:
        await engine.dispose()


async def _seed_conversation(
    conversations_api: _ConversationsAPI,
    *,
    user_id: str,
    conv_id: str,
    title: str | None,
    updated_at: datetime,
    message_count: int = 0,
) -> None:
    async with conversations_api.sessions() as session:
        session.add(
            Conversation(
                id=conv_id,
                user_id=user_id,
                thread_id=conv_id,
                title=title,
                created_at=updated_at,
                updated_at=updated_at,
                message_count=message_count,
            )
        )
        await session.commit()


@pytest.mark.anyio
async def test_lists_all_conversations_regardless_of_feedback(
    conversations_api: _ConversationsAPI,
) -> None:
    """RF-ADM-08: aparecen todas, no solo las calificadas — este endpoint no
    consulta ni depende de `Feedback`/`MessageFeedback` en absoluto."""
    now = datetime.now(UTC)
    await _seed_conversation(
        conversations_api,
        user_id="user",
        conv_id="c1",
        title="Sin ninguna calificación",
        updated_at=now,
        message_count=3,
    )

    response = await conversations_api.list_conversations("admin", "user")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == "c1"
    assert body["items"][0]["title"] == "Sin ninguna calificación"
    assert body["items"][0]["messageCount"] == 3


@pytest.mark.anyio
async def test_user_without_conversations_returns_empty_list_not_404(
    conversations_api: _ConversationsAPI,
) -> None:
    response = await conversations_api.list_conversations("admin", "user")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0}


@pytest.mark.anyio
async def test_pagination_is_stable_most_recent_first(
    conversations_api: _ConversationsAPI,
) -> None:
    now = datetime.now(UTC)
    for i in range(3):
        await _seed_conversation(
            conversations_api,
            user_id="user",
            conv_id=f"c{i}",
            title=f"Conversación {i}",
            updated_at=now + timedelta(minutes=i),
        )

    page1 = await conversations_api.list_conversations("admin", "user", page=1, page_size=2)
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 3
    assert [item["id"] for item in body1["items"]] == ["c2", "c1"]

    page2 = await conversations_api.list_conversations("admin", "user", page=2, page_size=2)
    body2 = page2.json()
    assert [item["id"] for item in page2.json()["items"]] == ["c0"]
    assert body2["total"] == 3


@pytest.mark.anyio
async def test_does_not_mix_conversations_from_another_user(
    conversations_api: _ConversationsAPI,
) -> None:
    now = datetime.now(UTC)
    await _seed_conversation(
        conversations_api, user_id="user", conv_id="mine", title="Mía", updated_at=now
    )
    await _seed_conversation(
        conversations_api, user_id="other", conv_id="ajena", title="Ajena", updated_at=now
    )

    response = await conversations_api.list_conversations("admin", "user")
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == "mine"


@pytest.mark.anyio
async def test_missing_user_returns_404(conversations_api: _ConversationsAPI) -> None:
    response = await conversations_api.list_conversations("admin", "missing")
    assert response.status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize(("actor", "code"), [(None, 401), ("user", 403)])
async def test_non_admin_rejected(
    conversations_api: _ConversationsAPI, actor: str | None, code: int
) -> None:
    response = await conversations_api.list_conversations(actor, "user")
    assert response.status_code == code
