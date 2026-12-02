"""Control temporal F1–F2 sobre PostgreSQL 16 desechable, con un grafo sintético."""

import json
import os
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import make_url

from rag.api import database, main
from rag.api.auth import create_access_token
from rag.api.models import Conversation, Message, User

_ANSWER = "El plazo consta en el artículo de control [doc1]."
_EVIDENCE = "Artículo sintético. El plazo del ensayo es de diez días."
_OLD = "Respuesta histórica sin procedencia."
_TURN = {
    "question": "¿Qué dispone la norma sintética?",
    "conversation_id": "legacy",
    "current_message_id": "current-question",
}
_DIRECT = {"question": "Consulta sintética de sesión.", "thread_id": "session-ci"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class SyntheticGraph:
    def __init__(self) -> None:
        self.calls = []
        self.checkpointer = SimpleNamespace(storage={})

    async def aget_state(self, _config):
        return SimpleNamespace(values={})

    def answer(self, request):
        self.calls.append([item.content for item in request["messages"]])
        document = Document(
            page_content=_EVIDENCE,
            metadata={"source": "fuente-ci.md", "chunk_id": "norma-ci", "doc_type": "normativa"},
        )
        return {"messages": [AIMessage(content=_ANSWER)], "sources": [document]}

    async def ainvoke(self, request, **_kwargs):
        return self.answer(request)

    async def astream(self, request, **_kwargs):
        yield "values", self.answer(request)


def credentials(actor: str, *, role: str = "user") -> dict[str, str]:
    token = create_access_token(actor, f"{actor}@example.test", role)
    return {"Authorization": f"Bearer {token}"}


def response_payload(reply: httpx.Response) -> dict:
    assert reply.status_code == 200, reply.status_code
    if reply.headers["content-type"].startswith("application/json"):
        return reply.json()
    frames = [row[6:] for row in reply.text.splitlines() if row.startswith("data: ")]
    assert frames[-1] == "[DONE]" and frames.count("[DONE]") == 1
    events = [json.loads(frame) for frame in frames[:-1]]
    assert not any(event["type"] == "error" for event in events)
    sources = [event for event in events if event["type"] == "sources"]
    assert len(sources) == 1
    return {
        **sources[0],
        "answer": "".join(event["content"] for event in events if event["type"] == "token"),
    }


async def schema():
    async with database.engine.connect() as connection:
        return await connection.run_sync(
            lambda conn: (
                {column["name"] for column in inspect(conn).get_columns("users")},
                {column["name"] for column in inspect(conn).get_columns("messages")},
                {index["name"]: index for index in inspect(conn).get_indexes("messages")},
            )
        )


@pytest.mark.anyio
async def test_postgresql_16_preserves_accounts_and_persists_one_final_answer(monkeypatch):
    url = make_url(os.environ["DATABASE_URL"])
    assert (url.drivername, url.host, url.database) == (
        "postgresql+asyncpg",
        "127.0.0.1",
        "atlas_ci",
    )
    graph = SyntheticGraph()
    monkeypatch.setattr(main, "_graph", graph)
    owner, other, admin = (
        credentials("owner"),
        credentials("other"),
        credentials("admin", role="admin"),
    )
    async with database.engine.connect() as connection:
        version = await connection.scalar(text("SHOW server_version"))
    assert version.startswith("16.")
    print(f"POSTGRESQL_VERIFIED={version}")

    try:
        users, messages, _ = await schema()
        assert {"session_version", "user_type"}.isdisjoint(users)
        assert "reply_to_message_id" not in messages
        await database.init_db()
        migrated = await schema()
        await database.init_db()
        assert await schema() == migrated
        assert {"session_version", "user_type"} <= migrated[0]
        assert "reply_to_message_id" in migrated[1]
        assert migrated[2]["uq_messages_reply_to"]["unique"] is True

        async with database.turn_session() as session:
            owner_row = await session.get(User, "owner")
            assert owner_row.email == "owner@example.test"
            assert owner_row.user_type is None and owner_row.session_version is None
            assert (await session.get(Message, "legacy-answer")).text == _OLD

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://atlas-ci.invalid"
        ) as client:
            assert (
                await client.post(
                    "/api/auth/register",
                    json={
                        "email": "disabled@example.test",
                        "password": "synthetic-registration-password",
                    },
                )
            ).status_code == 403
            history = "/api/conversations/legacy/messages"
            old_messages = (await client.get(history, headers=owner)).json()
            assert len(old_messages) == 3
            historical = next(
                message for message in old_messages if message["id"] == "legacy-answer"
            )
            assert historical["assistant_verified"] is False and historical["text"] == _OLD

            initial = response_payload(await client.post("/api/query", json=_TURN, headers=owner))
            assert initial["assistant_message_id"]
            assert initial["answer"] == _ANSWER
            assert initial["sources"][0]["fragments"][0]["content"] == _EVIDENCE
            assert _OLD not in graph.calls[0]
            reopened = SyntheticGraph()
            monkeypatch.setattr(main, "_graph", reopened)

            for path in ("/api/query/stream", "/api/query"):
                replay = response_payload(await client.post(path, json=_TURN, headers=owner))
                assert replay["assistant_message_id"] == initial["assistant_message_id"]
                assert (
                    replay["answer"] == initial["answer"]
                    and replay["sources"] == initial["sources"]
                )
                assert (await client.post(path, json=_TURN, headers=other)).status_code == 404
            assert len(graph.calls) == 1 and not reopened.calls
            saved = (await client.get(history, headers=owner)).json()
            matching = [
                message for message in saved if message["id"] == initial["assistant_message_id"]
            ]
            assert len(saved) == 4 and len(matching) == 1
            assert (
                matching[0]["assistant_verified"] is True
                and matching[0]["sources"] == initial["sources"]
            )

            reset = await client.patch(
                "/api/admin/users/owner/password",
                json={"password": "synthetic-atlas-reset-password"},
                headers=admin,
            )
            assert reset.status_code == 204
            for path in ("/api/query", "/api/query/stream"):
                assert (await client.post(path, json=_TURN, headers=owner)).status_code == 401
                assert (
                    response_payload(await client.post(path, json=_DIRECT, headers=other))["answer"]
                    == _ANSWER
                )
            signed_in = await client.post(
                "/api/auth/login",
                json={"email": "owner@example.test", "password": "synthetic-atlas-reset-password"},
            )
            assert signed_in.status_code == 200
            new_headers = {"Authorization": "Bearer " + signed_in.json()["access_token"]}
            assert (
                response_payload(await client.post("/api/query", json=_TURN, headers=new_headers))[
                    "assistant_message_id"
                ]
                == initial["assistant_message_id"]
            )
        async with database.turn_session() as session:
            replies = (
                await session.scalars(
                    select(Message).where(Message.reply_to_message_id == "current-question")
                )
            ).all()
            assert [reply.id for reply in replies] == [initial["assistant_message_id"]]
            assert (await session.get(Conversation, "legacy")).message_count == 4
        print("POSTGRES16_MIGRATION_REVOCATION_HISTORY=PASS")
    finally:
        await database.engine.dispose()
