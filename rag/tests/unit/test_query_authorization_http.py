"""C02: real HTTP dependencies, JWT, SQL ownership and checkpoint isolation.

ASGI stays in memory without the service-starting lifespan. Only provider,
retrieval and analysis calls are synthetic; the application graph is real.
"""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import jwt
import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from starlette.types import Message as ASGIMessage

import rag.api.database as database_module
import rag.api.main as main_module
import rag.api.rate_limit as rate_limit_module
import rag.api.routes.admin as admin_module
import rag.api.routes.auth as auth_routes
import rag.api.routes.conversations as conversation_routes
import rag.core.agent as agent_module
from rag.api.auth import create_access_token
from rag.api.conversation_lock import ConversationLockRegistry
from rag.api.models import Base, Conversation, Message, User
from rag.api.query_support import _make_config
from rag.api.rate_limit import ConcurrencyBackpressure, SlidingWindowRateLimiter
from rag.core.domain_scope import EnrichedQuery
from rag.core.observability import ActiveQueryTracker

_SECRET = "synthetic-query-authorization-secret-with-sufficient-entropy"
_THREAD = "same-client-thread"
_PRIVATE = {"owner": "PRIVATE_OWNER_752", "other": "PRIVATE_OTHER_619"}
_ROLES = {"owner": "user", "other": "user", "admin": "admin"}
_PATHS = ("/api/query", "/api/query/stream")
_ANSWER = "El uso de las playas está sujeto a las autoridades competentes [doc1]."
_DOCUMENT = "El uso de las playas está sujeto a las autoridades competentes."
_WAIT = 5.0


def _question(marker: str) -> str:
    return f"¿Qué autoridad regula el uso de las playas? {marker}"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class _QueryAPI:
    client: httpx.AsyncClient
    sessions: async_sessionmaker[AsyncSession]
    graph: Any
    checkpoint_read: AsyncMock
    engine: AsyncEngine
    analysis: list[tuple[str, str]] = field(default_factory=list)
    retrieval: list[str] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)

    def headers(self, actor: str) -> dict[str, str]:
        token = create_access_token(actor, f"{actor}@example.invalid", _ROLES.get(actor, "user"))
        return {"Authorization": f"Bearer {token}"}

    async def post(
        self, path: str, actor: str, body: dict, *, headers: dict | None = None
    ) -> httpx.Response:
        return await asyncio.wait_for(
            self.client.post(
                path, json=body, headers=self.headers(actor) if headers is None else headers
            ),
            timeout=_WAIT,
        )

    def reset_calls(self) -> None:
        self.analysis.clear()
        self.retrieval.clear()
        self.prompts.clear()
        self.checkpoint_read.reset_mock()

    def checkpoint_snapshot(self) -> dict:
        return copy.deepcopy(
            {
                "storage": self.graph.checkpointer.storage,
                "writes": self.graph.checkpointer.writes,
                "blobs": self.graph.checkpointer.blobs,
            }
        )

    async def sql_snapshot(self) -> dict:
        snapshot = {}
        async with self.sessions() as session:
            for model in (User, Conversation, Message):
                rows = (await session.execute(select(model).order_by(model.id))).scalars().all()
                snapshot[model.__tablename__] = [
                    {column.name: getattr(row, column.name) for column in model.__table__.columns}
                    for row in rows
                ]
        return snapshot


@pytest.fixture
async def query_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> AsyncIterator[_QueryAPI]:
    monkeypatch.setenv("JWT_SECRET_KEY", _SECRET)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'query-authorization.sqlite'}",
        connect_args={"timeout": 1},
        **({"pool_size": 1, "max_overflow": 0} if getattr(request, "param", False) else {}),
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    analysis: list[tuple[str, str]] = []
    retrieval: list[str] = []
    prompts: list[str] = []

    async def analyze(
        question: str, history: str, *, accepted_search: str | None = None
    ) -> EnrichedQuery:
        analysis.append((question, history))
        return EnrichedQuery(
            route="in_scope",
            standalone_question=question,
            expanded_query=question,
            doc_types=["normativa"],
        )

    async def retrieve(question: str) -> list[Document]:
        retrieval.append(question)
        return [
            Document(
                page_content=_DOCUMENT,
                metadata={
                    "source": "public-synthetic.md",
                    "chunk_id": "public-synthetic-1",
                    "doc_type": "normativa",
                },
            )
        ]

    async def generate(prompt: Any) -> AIMessage:
        prompts.append("\n".join(str(message.content) for message in prompt.to_messages()))
        return AIMessage(content=_ANSWER)

    monkeypatch.setattr(agent_module, "LEGAL_RESOLUTION_PROVENANCE_PATH", None)
    monkeypatch.setattr(agent_module, "enrich_query_async", analyze)
    monkeypatch.setattr(
        agent_module, "get_ensemble_retriever", lambda **_kwargs: RunnableLambda(retrieve)
    )
    monkeypatch.setattr(agent_module, "get_generation_llm", lambda: RunnableLambda(generate))
    monkeypatch.setattr(
        agent_module, "get_active_provider", lambda: SimpleNamespace(supports_system_role=True)
    )
    graph = agent_module.build_graph()
    checkpoint_read = AsyncMock(wraps=graph.aget_state)
    monkeypatch.setattr(graph, "aget_state", checkpoint_read)
    monkeypatch.setattr(main_module, "_graph", graph)
    monkeypatch.setattr(main_module, "CONVERSATION_LOCKS", ConversationLockRegistry())
    monkeypatch.setattr(main_module, "ACTIVE_QUERIES", ActiveQueryTracker())
    monkeypatch.setattr(
        main_module, "backpressure", ConcurrencyBackpressure(mode="enforce", max_concurrent=2)
    )
    monkeypatch.setattr(
        rate_limit_module, "query_rate_limiter", SlidingWindowRateLimiter(mode="off")
    )
    monkeypatch.setattr(database_module, "async_session_factory", sessions)

    # Keep the real dependency tree while routing all SQL to the fixture.
    monkeypatch.setattr(main_module.app, "dependency_overrides", {})
    now = datetime(2026, 1, 1, tzinfo=UTC)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add_all(
                [
                    User(
                        id=actor,
                        email=f"{actor}@example.invalid",
                        password_hash="synthetic-only",
                        role=role,
                    )
                    for actor, role in _ROLES.items()
                ]
            )
            session.add_all(
                [
                    Conversation(id=f"conv-{actor}", user_id=actor, thread_id=_THREAD)
                    for actor in _ROLES
                ]
            )
            session.add(
                Conversation(id="conv-sibling", user_id="owner", thread_id="sibling-thread")
            )
            for actor in _PRIVATE:
                session.add_all(
                    [
                        Message(
                            id=f"history-{actor}",
                            conversation_id=f"conv-{actor}",
                            role="user",
                            text=_question(_PRIVATE[actor]),
                            created_at=now,
                        ),
                        Message(
                            id=f"assistant-{actor}",
                            conversation_id=f"conv-{actor}",
                            role="assistant",
                            text=_ANSWER,
                            reply_to_message_id=f"history-{actor}",
                            created_at=now + timedelta(seconds=1),
                        ),
                    ]
                )
            session.add_all(
                [
                    Message(
                        id="current-owner",
                        conversation_id="conv-owner",
                        role="user",
                        text=_question("CURRENT_OWNER_225"),
                        created_at=now + timedelta(seconds=2),
                    ),
                    Message(
                        id="current-sibling",
                        conversation_id="conv-sibling",
                        role="user",
                        text=_question("CURRENT_OWNER_225"),
                        created_at=now + timedelta(seconds=2),
                    ),
                    Message(
                        id="current-assistant",
                        conversation_id="conv-owner",
                        role="assistant",
                        text=_question("CURRENT_OWNER_225"),
                        created_at=now + timedelta(seconds=3),
                    ),
                ]
            )
            await session.commit()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main_module.app), base_url="http://query.test"
        ) as client:
            yield _QueryAPI(
                client, sessions, graph, checkpoint_read, engine, analysis, retrieval, prompts
            )
    finally:
        await engine.dispose()


def _answer(response: httpx.Response, *, replay: bool = False) -> dict:
    assert response.status_code == 200, response.text
    if response.headers["content-type"].startswith("application/json"):
        result = response.json()
    else:
        assert response.headers["content-type"].startswith("text/event-stream")
        payloads = [
            line.removeprefix("data: ")
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        assert payloads[-1] == "[DONE]"
        assert payloads.count("[DONE]") == 1
        events = [json.loads(payload) for payload in payloads[:-1]]
        assert not any(event["type"] == "error" for event in events)
        sources = [event for event in events if event["type"] == "sources"]
        assert len(sources) == 1
        result = {
            **sources[0],
            "answer": "".join(event["content"] for event in events if event["type"] == "token"),
        }
    assert result["answer"] == _ANSWER
    assert result["query_route"] == (None if replay else "in_scope")
    assert len(result["sources"]) == 1
    group = result["sources"][0]
    assert group["source"] == "public-synthetic.md"
    assert len(group["fragments"]) == 1
    assert group["fragments"][0]["index"] == 1
    assert group["fragments"][0]["content"] == _DOCUMENT
    return result


async def _assert_rejection(
    api: _QueryAPI, response: httpx.Response, status: int, sql_before: dict, memory_before: dict
) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert set(response.json()) == {"detail"}
    assert isinstance(response.json()["detail"], str)
    assert "data:" not in response.text
    assert all(marker not in response.text for marker in _PRIVATE.values())
    assert not api.analysis and not api.retrieval and not api.prompts
    api.checkpoint_read.assert_not_awaited()
    assert await api.sql_snapshot() == sql_before
    assert api.checkpoint_snapshot() == memory_before
    assert main_module.ACTIVE_QUERIES.count == 0
    assert main_module.backpressure.in_flight == 0
    assert main_module.CONVERSATION_LOCKS._entries == {}


@pytest.mark.anyio
@pytest.mark.parametrize("path", _PATHS)
@pytest.mark.parametrize("credential", ["missing", "bad-signature", "expired", "deleted"])
async def test_query_http_requires_a_live_authenticated_user(
    query_api: _QueryAPI, path: str, credential: str
) -> None:
    api = query_api
    headers: dict[str, str] = {}
    if credential == "deleted":
        headers = api.headers("deleted")
    elif credential in {"bad-signature", "expired"}:
        now = datetime.now(UTC)
        token = jwt.encode(
            {
                "sub": "owner",
                "email": "owner@example.invalid",
                "role": "user",
                "iat": now - timedelta(minutes=2),
                "exp": now - timedelta(minutes=1)
                if credential == "expired"
                else now + timedelta(minutes=1),
            },
            _SECRET if credential == "expired" else "different-synthetic-signing-secret",
            algorithm="HS256",
        )
        headers = {"Authorization": f"Bearer {token}"}
    body = {"question": _question("AUTH_CONTROL"), "thread_id": _THREAD}
    sql_before, memory_before = await api.sql_snapshot(), api.checkpoint_snapshot()
    response = await api.post(path, "owner", body, headers=headers)
    await _assert_rejection(api, response, 401, sql_before, memory_before)


@pytest.mark.anyio
@pytest.mark.parametrize("path", _PATHS)
@pytest.mark.parametrize("warm", [False, True], ids=["cold", "warm"])
@pytest.mark.parametrize("actor", ["other", "admin"])
async def test_foreign_conversation_is_rejected_even_with_a_warm_checkpoint_or_admin_role(
    query_api: _QueryAPI, path: str, warm: bool, actor: str
) -> None:
    api = query_api
    if warm:
        _answer(
            await api.post(
                path,
                "owner",
                {"question": _question("OWNER_WARMUP"), "conversation_id": "conv-owner"},
            )
        )
    api.reset_calls()
    sql_before, memory_before = await api.sql_snapshot(), api.checkpoint_snapshot()
    response = await api.post(
        path,
        actor,
        {
            "question": _question("FOREIGN_ATTEMPT"),
            "conversation_id": "conv-owner",
            "thread_id": _THREAD,
        },
    )
    await _assert_rejection(api, response, 404, sql_before, memory_before)


@pytest.mark.anyio
@pytest.mark.parametrize("path", _PATHS)
@pytest.mark.parametrize("kind", ["missing", "sibling", "assistant", "text-mismatch"])
async def test_query_http_validates_current_message_inside_the_owned_conversation(
    query_api: _QueryAPI, path: str, kind: str
) -> None:
    api = query_api
    identities = {
        "missing": "missing-message",
        "sibling": "current-sibling",
        "assistant": "current-assistant",
        "text-mismatch": "current-owner",
    }
    body = {
        "question": _question("DISCORDANT_332" if kind == "text-mismatch" else "CURRENT_OWNER_225"),
        "conversation_id": "conv-owner",
        "current_message_id": identities[kind],
        "thread_id": _THREAD,
    }
    sql_before, memory_before = await api.sql_snapshot(), api.checkpoint_snapshot()
    response = await api.post(path, "owner", body)
    await _assert_rejection(api, response, 422, sql_before, memory_before)


@pytest.mark.anyio
@pytest.mark.parametrize("path", _PATHS)
@pytest.mark.parametrize(
    "persisted", [False, True], ids=["explicit-thread", "persisted-conversations"]
)
async def test_same_client_thread_is_isolated_for_two_users_in_cold_and_warm_turns(
    query_api: _QueryAPI, path: str, persisted: bool
) -> None:
    api = query_api
    sql_before = await api.sql_snapshot()
    turns = {"owner": [], "other": []}
    for number in (1, 2):
        for actor, foreign in (("owner", "other"), ("other", "owner")):
            marker = f"TURN_{actor.upper()}_{number}_798"
            question = _question(marker)
            body = {"question": question, "thread_id": _THREAD}
            if persisted:
                body["conversation_id"] = f"conv-{actor}"
            before_analysis = len(api.analysis)
            before_prompts = len(api.prompts)
            response = await api.post(path, actor, body)
            _answer(response)
            assert len(api.analysis) == before_analysis + 1
            assert len(api.prompts) == before_prompts + 1
            seen_question, history = api.analysis[-1]
            assert seen_question == question
            assert marker in api.prompts[-1]
            assert _PRIVATE[foreign] not in history + api.prompts[-1] + response.text
            assert all(old not in history + api.prompts[-1] for old in turns[foreign])
            if number == 1:
                if persisted:
                    assert _PRIVATE[actor] in history
                else:
                    assert history == ""
            else:
                assert turns[actor][0] in history
            turns[actor].append(marker)

    keys = []
    for actor, foreign in (("owner", "other"), ("other", "owner")):
        config = _make_config(actor, f"conv-{actor}" if persisted else None, _THREAD)
        keys.append(config["configurable"]["thread_id"])
        state = await asyncio.wait_for(api.graph.aget_state(config), timeout=_WAIT)
        history = "\n".join(str(message.content) for message in state.values["messages"])
        assert all(marker in history for marker in turns[actor])
        assert all(marker not in history for marker in turns[foreign])
        assert _PRIVATE[foreign] not in history
        if persisted:
            assert _PRIVATE[actor] in history
        else:
            assert _PRIVATE[actor] not in history
    assert keys[0] != keys[1]
    assert set(api.graph.checkpointer.storage) == set(keys)
    assert len(api.analysis) == len(api.retrieval) == len(api.prompts) == 4
    assert await api.sql_snapshot() == sql_before
    assert main_module.ACTIVE_QUERIES.count == 0
    assert main_module.backpressure.in_flight == 0
    assert main_module.CONVERSATION_LOCKS._entries == {}


async def _post_sse_until_disconnect(api: _QueryAPI, body: dict, disconnect: asyncio.Event) -> None:
    headers = {
        **api.headers("owner"),
        "Content-Type": "application/json",
    }
    request = [{"type": "http.request", "body": json.dumps(body).encode()}]

    async def receive() -> ASGIMessage:
        if request:
            return request.pop()
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: ASGIMessage) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == 200

    await main_module.app(
        {
            "type": "http",
            "asgi": {"spec_version": "2.3"},
            "method": "POST",
            "path": "/api/query/stream",
            "headers": [(key.lower().encode(), value.encode()) for key, value in headers.items()],
            "query_string": b"",
        },
        receive,
        send,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("query_api", [True], indirect=True, ids=["one-sql-connection"])
@pytest.mark.parametrize(
    ("path", "disconnect"),
    [
        pytest.param("/api/query", False, id="json"),
        pytest.param("/api/query/stream", False, id="sse"),
        pytest.param("/api/query/stream", True, id="sse-disconnect"),
    ],
)
async def test_query_releases_auth_connection_before_generation(
    query_api: _QueryAPI, path: str, disconnect: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    generating, resume, disconnected = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def generate(prompt: Any) -> AIMessage:
        if "HOLD_FIRST_QUERY" in prompt.to_string():
            generating.set()
            await resume.wait()
        return AIMessage(content=_ANSWER)

    monkeypatch.setattr(agent_module, "get_generation_llm", lambda: RunnableLambda(generate))
    first_body = {"question": _question("HOLD_FIRST_QUERY"), "thread_id": "first"}
    first = asyncio.create_task(
        _post_sse_until_disconnect(query_api, first_body, disconnected)
        if disconnect
        else query_api.post(path, "owner", first_body)
    )
    try:
        await asyncio.wait_for(generating.wait(), timeout=_WAIT)
        assert query_api.engine.pool.checkedout() == 0, "Authentication holds the SQL connection"
        second = await query_api.post(
            path, "other", {"question": _question("SECOND_QUERY"), "thread_id": "second"}
        )
        _answer(second)
        assert not first.done()
        if disconnect:
            disconnected.set()
        else:
            resume.set()
        result = await asyncio.wait_for(first, timeout=_WAIT)
        if result is not None:
            _answer(result)
    finally:
        if not first.done():
            first.cancel()
        await asyncio.gather(first, return_exceptions=True)
    assert query_api.engine.pool.checkedout() == 0
    assert main_module.ACTIVE_QUERIES.count == 0
    assert main_module.backpressure.in_flight == 0
    if disconnect:
        _answer(
            await query_api.post(
                path, "other", {"question": _question("AFTER_DISCONNECT"), "thread_id": "third"}
            )
        )
        assert query_api.engine.pool.checkedout() == 0


@pytest.mark.anyio
async def test_admin_route_uses_current_database_role(query_api: _QueryAPI) -> None:
    stale = create_access_token("owner", "owner@example.invalid", "admin")
    denied = await query_api.client.get(
        "/api/admin/users", headers={"Authorization": f"Bearer {stale}"}
    )
    assert denied.status_code == 403
    assert query_api.engine.pool.checkedout() == 0
    allowed = await query_api.client.get("/api/admin/users", headers=query_api.headers("admin"))
    assert allowed.status_code == 200
    assert allowed.json()["total"] == len(_ROLES)


@pytest.mark.anyio
@pytest.mark.parametrize("path", _PATHS)
async def test_password_reset_revokes_prior_tokens_on_the_next_query(
    query_api: _QueryAPI, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = query_api.headers("owner")
    other = query_api.headers("other")
    body = {"question": _question("SESSION_CHECK")}
    _answer(await query_api.post(path, "owner", body, headers=previous))
    query_api.reset_calls()

    monkeypatch.setattr(admin_module, "hash_password_async", AsyncMock(return_value="new-hash"))
    reset = await query_api.client.patch(
        "/api/admin/users/owner/password",
        headers=query_api.headers("admin"),
        json={"password": "synthetic-new-password"},
    )
    assert reset.status_code == 204

    rejected = await query_api.post(path, "owner", body, headers=previous)
    assert rejected.status_code == 401
    assert query_api.engine.pool.checkedout() == 0
    assert query_api.analysis == query_api.retrieval == query_api.prompts == []
    query_api.checkpoint_read.assert_not_awaited()
    _answer(await query_api.post(path, "other", body, headers=other))

    verify = AsyncMock(return_value=True)
    monkeypatch.setattr(auth_routes, "verify_password_async", verify)
    monkeypatch.setattr(auth_routes, "needs_rehash", lambda _: False)
    login = await query_api.client.post(
        "/api/auth/login",
        json={"email": "owner@example.invalid", "password": "synthetic-new-password"},
    )
    assert login.status_code == 200
    verify.assert_awaited_once_with("synthetic-new-password", "new-hash")
    current = {"Authorization": f"Bearer {login.json()['access_token']}"}
    _answer(await query_api.post(path, "owner", body, headers=current))

    reset = await query_api.client.patch(
        "/api/admin/users/owner/password",
        headers=query_api.headers("admin"),
        json={"password": "synthetic-new-password"},
    )
    assert reset.status_code == 204
    assert (await query_api.post(path, "owner", body, headers=current)).status_code == 401


@pytest.mark.anyio
async def test_opportunistic_rehash_does_not_revoke_an_existing_session(
    query_api: _QueryAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing = query_api.headers("owner")
    monkeypatch.setattr(auth_routes, "verify_password_async", AsyncMock(return_value=True))
    monkeypatch.setattr(auth_routes, "needs_rehash", lambda _: True)
    rehash = AsyncMock(return_value="same-password-rehashed")
    monkeypatch.setattr(auth_routes, "hash_password_async", rehash)

    login = await query_api.client.post(
        "/api/auth/login",
        json={"email": "owner@example.invalid", "password": "synthetic-original-password"},
    )

    assert login.status_code == 200
    rehash.assert_awaited_once()
    current = {"Authorization": f"Bearer {login.json()['access_token']}"}
    for headers in (existing, current):
        assert (await query_api.client.get("/api/auth/me", headers=headers)).status_code == 200


@pytest.mark.anyio
async def test_login_started_before_reset_does_not_get_the_new_session_version(
    query_api: _QueryAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    verification_started, reset_finished = asyncio.Event(), asyncio.Event()

    async def verify(password: str, stored_hash: str) -> bool:
        assert password == "synthetic-original-password"
        assert stored_hash == "synthetic-only"
        verification_started.set()
        await reset_finished.wait()
        return True

    monkeypatch.setattr(auth_routes, "verify_password_async", verify)
    monkeypatch.setattr(auth_routes, "needs_rehash", lambda _: False)
    monkeypatch.setattr(admin_module, "hash_password_async", AsyncMock(return_value="new-hash"))
    async with asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(
            query_api.client.post(
                "/api/auth/login",
                json={"email": "owner@example.invalid", "password": "synthetic-original-password"},
            )
        )
        await asyncio.wait_for(verification_started.wait(), timeout=_WAIT)
        reset = await query_api.client.patch(
            "/api/admin/users/owner/password",
            headers=query_api.headers("admin"),
            json={"password": "synthetic-new-password"},
        )
        assert reset.status_code == 204
        reset_finished.set()

    login = pending.result()
    assert login.status_code == 200
    stale = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await query_api.client.get("/api/auth/me", headers=stale)).status_code == 401


@pytest.mark.anyio
@pytest.mark.parametrize("first", _PATHS)
async def test_finalized_answer_replays_once_across_json_and_sse_after_restart(
    query_api: _QueryAPI, first: str
) -> None:
    body = {
        "question": _question("CURRENT_OWNER_225"),
        "conversation_id": "conv-owner",
        "current_message_id": "current-owner",
    }
    initial = _answer(await query_api.post(first, "owner", body))
    saved_id = initial["assistant_message_id"]
    assert saved_id
    assert len(query_api.prompts) == 1
    await query_api.graph.checkpointer.adelete_thread(
        _make_config("owner", "conv-owner", None)["configurable"]["thread_id"]
    )
    for transport in _PATHS:
        result = _answer(await query_api.post(transport, "owner", body), replay=True)
        assert result["assistant_message_id"] == saved_id
        assert result["sources"] == initial["sources"]
    assert len(query_api.prompts) == 1
    snapshot = await query_api.sql_snapshot()
    assert [
        row["id"] for row in snapshot["messages"] if row["reply_to_message_id"] == "current-owner"
    ] == [saved_id]
    assert (
        next(row for row in snapshot["conversations"] if row["id"] == "conv-owner")["message_count"]
        == 1
    )


@pytest.mark.anyio
@pytest.mark.parametrize("path", _PATHS)
async def test_failed_write_discards_unsaved_turn_and_allows_retry(
    query_api: _QueryAPI, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    body = {
        "question": _question("CURRENT_OWNER_225"),
        "conversation_id": "conv-owner",
        "current_message_id": "current-owner",
    }
    baseline = await query_api.sql_snapshot()
    persist = main_module.persist_answer
    with monkeypatch.context() as patch:
        patch.setattr(
            main_module, "persist_answer", AsyncMock(side_effect=RuntimeError("synthetic"))
        )
        response = await query_api.post(path, "owner", body)
    if path.endswith("/stream"):
        assert response.status_code == 200
        assert '"type": "error"' in response.text and "[DONE]" not in response.text
    else:
        assert response.status_code == 500
    assert query_api.engine.pool.checkedout() == 0
    assert await query_api.sql_snapshot() == baseline
    assert not query_api.checkpoint_snapshot()["storage"]
    assert main_module.persist_answer is persist
    assert _answer(await query_api.post(path, "owner", body))["assistant_message_id"]


@pytest.mark.anyio
async def test_closing_sse_during_progress_preserves_question_and_allows_same_turn_retry(
    query_api: _QueryAPI,
) -> None:
    body = {
        "question": _question("CURRENT_OWNER_225"),
        "conversation_id": "conv-owner",
        "current_message_id": "current-owner",
    }
    baseline = await query_api.sql_snapshot()
    response = await main_module.query_stream(main_module.QueryRequest(**body), {"sub": "owner"})
    progress = await anext(response.body_iterator)
    assert '"type": "status"' in progress
    await response.body_iterator.aclose()
    assert await query_api.sql_snapshot() == baseline
    assert not query_api.checkpoint_snapshot()["storage"]
    assert _answer(await query_api.post("/api/query/stream", "owner", body))["assistant_message_id"]


@pytest.mark.anyio
@pytest.mark.parametrize("query_api", [True], indirect=True, ids=["one-sql-connection"])
@pytest.mark.parametrize("mutation", ["none", "rename", "delete"])
async def test_title_releases_sql_during_generation_and_preserves_concurrent_changes(
    query_api: _QueryAPI, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    generating, resume = asyncio.Event(), asyncio.Event()

    async def generate(messages: list[HumanMessage]) -> AIMessage:
        if "PRIMER_TITULO" in messages[0].content:
            generating.set()
            await resume.wait()
            return AIMessage(content="Título generado")
        return AIMessage(content="Título paralelo")

    llm = SimpleNamespace(ainvoke=generate)
    monkeypatch.setattr(
        conversation_routes, "get_provider", lambda: SimpleNamespace(create_llm=lambda **_: llm)
    )
    monkeypatch.setattr(
        main_module.app.state, "conversation_locks", main_module.CONVERSATION_LOCKS, raising=False
    )
    owner = query_api.headers("owner")
    title_path = "/api/conversations/generate-title"
    conversation_path = "/api/conversations/conv-owner"
    first = asyncio.create_task(
        query_api.client.post(
            title_path,
            headers=owner,
            json={"first_message": "PRIMER_TITULO", "conversation_id": "conv-owner"},
        )
    )
    expected_title = "Título generado"
    try:
        await asyncio.wait_for(generating.wait(), timeout=_WAIT)
        assert query_api.engine.pool.checkedout() == 0, "La generación de títulos retiene SQL"
        second = await asyncio.wait_for(
            query_api.client.post(
                title_path,
                headers=query_api.headers("other"),
                json={"first_message": "OTRO_TITULO", "conversation_id": "conv-other"},
            ),
            timeout=_WAIT,
        )
        assert second.status_code == 200
        assert second.json() == {"title": "Título paralelo"}
        assert not first.done()
        if mutation == "rename":
            expected_title = "Título manual"
            rename = await asyncio.wait_for(
                query_api.client.patch(
                    conversation_path, headers=owner, json={"title": expected_title}
                ),
                timeout=_WAIT,
            )
            assert rename.status_code == 200
        elif mutation == "delete":
            delete = await asyncio.wait_for(
                query_api.client.delete(conversation_path, headers=owner), timeout=_WAIT
            )
            assert delete.status_code == 204
        resume.set()
        result = await asyncio.wait_for(first, timeout=_WAIT)
    finally:
        if not first.done():
            first.cancel()
        await asyncio.gather(first, return_exceptions=True)

    assert query_api.engine.pool.checkedout() == 0
    async with query_api.sessions() as session:
        conversation = await session.get(Conversation, "conv-owner")
    if mutation == "delete":
        assert result.status_code == 404
        assert conversation is None
    else:
        assert result.status_code == 200
        assert result.json() == {"title": expected_title}
        assert conversation is not None and conversation.title == expected_title
