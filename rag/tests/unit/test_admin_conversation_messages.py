"""Contrato HTTP de leer los mensajes de una conversación ajena (RF-ADM-08).

Solo lectura: no hay ruta para editar, calificar ni eliminar desde el panel.
Cada lectura exitosa se audita (RNF-ADM-04) porque expone contenido privado
de otra persona, no solo metadatos de su cuenta.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import rag.api.routes.admin as admin_module
from rag.api.auth import create_access_token
from rag.api.database import get_session
from rag.api.models import AdminAuditLog, Base, Conversation, Message, User
from rag.api.passwords import hash_password

_PASSWORD = "credencial-sintetica-mensajes"
_ROLES = {"admin": "admin", "user": "user", "other": "user"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class _MessagesAPI:
    client: httpx.AsyncClient
    sessions: async_sessionmaker[AsyncSession]

    def token_for(self, ident: str) -> str:
        return create_access_token(ident, f"{ident}@example.test", _ROLES[ident])

    async def view_messages(
        self, actor: str | None, uid: str, conversation_id: str
    ) -> httpx.Response:
        headers = {}
        if actor is not None:
            headers["Authorization"] = f"Bearer {self.token_for(actor)}"
        return await self.client.get(
            f"/api/admin/users/{uid}/conversations/{conversation_id}/messages",
            headers=headers,
        )

    async def audit_rows(self) -> list[AdminAuditLog]:
        async with self.sessions() as session:
            result = await session.execute(
                select(AdminAuditLog).where(AdminAuditLog.action == "view_conversation")
            )
            return list(result.scalars().all())


@pytest.fixture
async def messages_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_MessagesAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", "synthetic-messages-secret")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        password_hash = hash_password(_PASSWORD)
        now = datetime.now(UTC)
        async with sessions() as seed:
            seed.add_all(
                User(
                    id=ident, email=f"{ident}@example.test", role=role, password_hash=password_hash
                )
                for ident, role in _ROLES.items()
            )
            seed.add(
                Conversation(
                    id="conv-1",
                    user_id="user",
                    thread_id="conv-1",
                    title="Mi conversación",
                    created_at=now,
                    updated_at=now,
                    message_count=2,
                )
            )
            seed.add(
                Conversation(
                    id="conv-2",
                    user_id="other",
                    thread_id="conv-2",
                    title="Conversación de otra persona",
                    created_at=now,
                    updated_at=now,
                    message_count=0,
                )
            )
            seed.add(
                Message(
                    id="m1",
                    conversation_id="conv-1",
                    role="user",
                    text="¿Puedo pescar en esta playa?",
                    created_at=now,
                )
            )
            seed.add(
                Message(
                    id="m2",
                    conversation_id="conv-1",
                    role="assistant",
                    text="Depende de la zona.",
                    sources=[{"title": "Decreto X"}],
                    created_at=now,
                )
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
            yield _MessagesAPI(client, sessions)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_returns_messages_in_the_same_order_the_owner_would_see(
    messages_api: _MessagesAPI,
) -> None:
    response = await messages_api.view_messages("admin", "user", "conv-1")
    assert response.status_code == 200
    body = response.json()
    assert [m["role"] for m in body] == ["user", "assistant"]
    assert body[0]["text"] == "¿Puedo pescar en esta playa?"
    assert body[1]["sources"] == [{"title": "Decreto X"}]


@pytest.mark.anyio
async def test_each_read_adds_its_own_audit_row(messages_api: _MessagesAPI) -> None:
    for _ in range(2):
        response = await messages_api.view_messages("admin", "user", "conv-1")
        assert response.status_code == 200

    rows = await messages_api.audit_rows()
    assert len(rows) == 2
    for row in rows:
        assert row.target_user_id == "user"
        assert row.target_email == "user@example.test"
        assert row.after_value == {"conversationId": "conv-1"}
        assert row.before_value is None


@pytest.mark.anyio
async def test_conversation_belonging_to_a_different_uid_is_404_not_leaked(
    messages_api: _MessagesAPI,
) -> None:
    """`conv-2` existe y pertenece a `other`, no a `user`: pedirla con el
    `uid` de `user` en la URL debe dar 404, no 200 con el contenido ajeno."""
    response = await messages_api.view_messages("admin", "user", "conv-2")
    assert response.status_code == 404
    assert (await messages_api.audit_rows()) == []


@pytest.mark.anyio
async def test_missing_user_returns_404(messages_api: _MessagesAPI) -> None:
    response = await messages_api.view_messages("admin", "missing", "conv-1")
    assert response.status_code == 404


@pytest.mark.anyio
async def test_missing_conversation_returns_404(messages_api: _MessagesAPI) -> None:
    response = await messages_api.view_messages("admin", "user", "missing")
    assert response.status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize(("actor", "code"), [(None, 401), ("user", 403)])
async def test_non_admin_rejected(messages_api: _MessagesAPI, actor: str | None, code: int) -> None:
    response = await messages_api.view_messages(actor, "user", "conv-1")
    assert response.status_code == code
    assert (await messages_api.audit_rows()) == []
