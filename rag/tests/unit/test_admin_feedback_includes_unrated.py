"""RF-ADM-09 — `/api/admin/feedback` y `/api/admin/message-feedback` listan
TODAS las conversaciones/mensajes de asistente, calificados o no, con filtro
por email de usuario (no solo las filas de `Feedback`/`MessageFeedback`).

Contrato HTTP real (FastAPI + SQLite), mismo patrón que
`test_admin_user_conversations.py` para RF-ADM-08.
"""

from __future__ import annotations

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
from rag.api.models import Base, Conversation, Feedback, Message, MessageFeedback, User
from rag.api.passwords import hash_password

_PASSWORD = "credencial-sintetica-feedback-sin-calificar"
_NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class _FeedbackAPI:
    client: httpx.AsyncClient
    sessions: async_sessionmaker[AsyncSession]

    def token_for(self, ident: str) -> str:
        return create_access_token(ident, f"{ident}@example.test", "admin")

    async def get(self, path: str, **params: object) -> httpx.Response:
        return await self.client.get(
            path,
            params=params,
            headers={"Authorization": f"Bearer {self.token_for('admin')}"},
        )


@pytest.fixture
async def feedback_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_FeedbackAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", "synthetic-unrated-feedback-secret")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        password_hash = hash_password(_PASSWORD)
        async with sessions() as seed:
            seed.add_all(
                [
                    User(
                        id="admin",
                        email="admin@example.test",
                        role="admin",
                        password_hash=password_hash,
                    ),
                    User(
                        id="alice",
                        email="alice@example.test",
                        role="user",
                        password_hash=password_hash,
                    ),
                    User(
                        id="bob", email="bob@example.test", role="user", password_hash=password_hash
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
            yield _FeedbackAPI(client, sessions)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_unrated_conversation_appears_alongside_a_rated_one(
    feedback_api: _FeedbackAPI,
) -> None:
    async with feedback_api.sessions() as session:
        session.add_all(
            [
                Conversation(
                    id="c-rated",
                    user_id="alice",
                    thread_id="t1",
                    title="Calificada",
                    created_at=_NOW,
                    updated_at=_NOW,
                ),
                Conversation(
                    id="c-unrated",
                    user_id="alice",
                    thread_id="t2",
                    title="Sin calificar",
                    created_at=_NOW - timedelta(hours=1),
                    updated_at=_NOW - timedelta(hours=1),
                ),
                Feedback(
                    id="fb-1",
                    user_id="alice",
                    user_email="alice@example.test",
                    ratings={"tone": 5, "length": 5, "usability": 5, "overall": 5},
                    comment="muy bien",
                    conversation_id="c-rated",
                    conversation_title="Calificada",
                    created_at=_NOW,
                ),
            ]
        )
        await session.commit()

    response = await feedback_api.get("/api/admin/feedback")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert body["ratedTotal"] == 1

    by_id = {item["id"]: item for item in body["items"]}
    rated = by_id["c-rated"]
    assert rated["rated"] is True
    assert rated["ratings"]["overall"] == 5
    assert rated["comment"] == "muy bien"

    unrated = by_id["c-unrated"]
    assert unrated["rated"] is False
    assert unrated["ratings"] is None
    assert unrated["comment"] is None


@pytest.mark.anyio
async def test_feedback_without_a_conversation_still_appears(
    feedback_api: _FeedbackAPI,
) -> None:
    """Feedback general (`conversation_id=None`, ver `FeedbackRequest` en
    `schemas.py`) no cuelga de ninguna `Conversation`, pero debe seguir
    apareciendo — de otro modo quedaría invisible para el admin."""
    async with feedback_api.sessions() as session:
        session.add_all(
            [
                Conversation(
                    id="c-1",
                    user_id="alice",
                    thread_id="t1",
                    title="Charla",
                    created_at=_NOW,
                    updated_at=_NOW,
                ),
                Feedback(
                    id="fb-general",
                    user_id="alice",
                    user_email="alice@example.test",
                    ratings={"tone": 2, "length": 2, "usability": 2, "overall": 2},
                    conversation_id=None,
                    conversation_title=None,
                    created_at=_NOW - timedelta(hours=1),
                ),
            ]
        )
        await session.commit()

    response = await feedback_api.get("/api/admin/feedback")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert body["ratedTotal"] == 1
    ids = {item["id"] for item in body["items"]}
    assert ids == {"c-1", "fb-general"}
    general = next(item for item in body["items"] if item["id"] == "fb-general")
    assert general["rated"] is True
    assert general["conversationTitle"] is None


@pytest.mark.anyio
async def test_rating_range_filter_excludes_unrated_conversations(
    feedback_api: _FeedbackAPI,
) -> None:
    async with feedback_api.sessions() as session:
        session.add_all(
            [
                Conversation(
                    id="c-rated",
                    user_id="alice",
                    thread_id="t1",
                    created_at=_NOW,
                    updated_at=_NOW,
                ),
                Conversation(
                    id="c-unrated",
                    user_id="alice",
                    thread_id="t2",
                    created_at=_NOW,
                    updated_at=_NOW,
                ),
                Feedback(
                    id="fb-1",
                    user_id="alice",
                    user_email="alice@example.test",
                    ratings={"tone": 5, "length": 5, "usability": 5, "overall": 5},
                    conversation_id="c-rated",
                    created_at=_NOW,
                ),
            ]
        )
        await session.commit()

    # Solo `max_overall` (sin `min_overall`): sin la protección explícita de
    # `rated.is_(True)`, una fila sin calificación (NULL) podría colarse como
    # si su calificación fuera 0, que sí es <= cualquier `max_overall`.
    response = await feedback_api.get("/api/admin/feedback", max_overall=3)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 0
    assert body["items"] == []


@pytest.mark.anyio
async def test_q_filters_by_user_email(feedback_api: _FeedbackAPI) -> None:
    async with feedback_api.sessions() as session:
        session.add_all(
            [
                Conversation(
                    id="c-alice",
                    user_id="alice",
                    thread_id="t1",
                    created_at=_NOW,
                    updated_at=_NOW,
                ),
                Conversation(
                    id="c-bob",
                    user_id="bob",
                    thread_id="t2",
                    created_at=_NOW,
                    updated_at=_NOW,
                ),
            ]
        )
        await session.commit()

    response = await feedback_api.get("/api/admin/feedback", q="ALICE")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == "c-alice"


@pytest.mark.anyio
async def test_unrated_assistant_message_appears_but_user_message_never_does(
    feedback_api: _FeedbackAPI,
) -> None:
    async with feedback_api.sessions() as session:
        session.add(
            Conversation(
                id="c-1", user_id="alice", thread_id="t1", created_at=_NOW, updated_at=_NOW
            )
        )
        session.add_all(
            [
                Message(
                    id="m-question",
                    conversation_id="c-1",
                    role="user",
                    text="¿Puedo?",
                    created_at=_NOW,
                ),
                Message(
                    id="m-rated",
                    conversation_id="c-1",
                    role="assistant",
                    text="Sí, con permiso.",
                    created_at=_NOW + timedelta(minutes=1),
                ),
                Message(
                    id="m-unrated",
                    conversation_id="c-1",
                    role="assistant",
                    text="Depende.",
                    created_at=_NOW + timedelta(minutes=2),
                ),
                MessageFeedback(
                    id="mf-1",
                    user_id="alice",
                    user_email="alice@example.test",
                    conversation_id="c-1",
                    message_id="m-rated",
                    ratings={"pertinence": 4, "accuracy": 4},
                    created_at=_NOW + timedelta(minutes=1),
                ),
            ]
        )
        await session.commit()

    response = await feedback_api.get("/api/admin/message-feedback")
    assert response.status_code == 200, response.text
    body = response.json()
    ids = {item["id"] for item in body["items"]}
    assert ids == {"m-rated", "m-unrated"}
    assert "m-question" not in ids
    assert body["total"] == 2
    assert body["ratedTotal"] == 1

    unrated = next(item for item in body["items"] if item["id"] == "m-unrated")
    assert unrated["rated"] is False
    assert unrated["ratings"] is None
    assert unrated["expectedAnswer"] is None
