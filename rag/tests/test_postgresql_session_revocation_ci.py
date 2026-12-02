"""Comprobación temporal con el PostgreSQL desechable del runner."""

import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url

import rag.api.database as database
import rag.api.main as main
import rag.core.agent as agent
from rag.api.auth import create_access_token
from rag.api.models import User

_PATHS = ("/api/query", "/api/query/stream")
_QUESTION = {
    "question": "Consulta sintética del control de sesión",
    "thread_id": "ci-revocation",
}
_ANSWER = "Respuesta sintética para verificar la sesión."
_OLD_PASSWORD = "synthetic-postgres-old-password"
_NEW_PASSWORD = "synthetic-postgres-new-password"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class SyntheticGraph:
    def __init__(self):
        self.calls = 0
        self.checkpointer = SimpleNamespace(storage={})

    def answer(self):
        self.calls += 1
        return {"messages": [AIMessage(content=_ANSWER)]}

    async def ainvoke(self, *_args, **_kwargs):
        return self.answer()

    async def astream(self, *_args, **_kwargs):
        yield "values", self.answer()


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def legacy(user: str, role: str = "user") -> dict[str, str]:
    return headers(create_access_token(user, f"{user}@example.test", role))


async def verify_queries(client, credentials, expected):
    for path in _PATHS:
        response = await client.post(path, json=_QUESTION, headers=credentials)
        assert response.status_code == expected, (path, response.status_code)
        if expected == 401:
            assert response.json() == {"detail": "Sesión expirada."}
        elif path.endswith("/stream"):
            assert response.headers["content-type"].startswith("text/event-stream")
            data = [
                line.removeprefix("data: ")
                for line in response.text.splitlines()
                if line.startswith("data: ")
            ]
            assert data[-1] == "[DONE]"
            events = [json.loads(payload) for payload in data[:-1]]
            assert not any(event["type"] == "error" for event in events)
            assert (
                "".join(
                    event["content"] for event in events if event["type"] == "token"
                )
                == _ANSWER
            )
        else:
            assert response.json()["answer"] == _ANSWER


async def columns():
    async with database.engine.connect() as connection:
        return await connection.run_sync(
            lambda conn: inspect(conn).get_columns("users")
        )


@pytest.mark.anyio
async def test_existing_postgresql_boot_and_reset(monkeypatch: pytest.MonkeyPatch):
    target = make_url(os.environ["DATABASE_URL"])
    assert (target.drivername, target.host, target.database) == (
        "postgresql+asyncpg",
        "127.0.0.1",
        "atlas_ci",
    )
    assert "session_version" not in {column["name"] for column in await columns()}
    owner, other, admin = legacy("owner"), legacy("other"), legacy("admin", "admin")
    graph = SyntheticGraph()

    @asynccontextmanager
    async def no_chroma() -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(main, "init_retrievers", lambda: None)
    monkeypatch.setattr(main, "close_retrievers", lambda: None)
    monkeypatch.setattr(main, "open_chroma_query", no_chroma)
    monkeypatch.setattr(agent, "build_graph", lambda **_kwargs: graph)
    async with main.lifespan(main.app):
        assert main.app.state.graph is graph
        assert "session_version" in {column["name"] for column in await columns()}
        await database.init_db()
        async with database.async_session_factory() as session:
            version = await session.scalar(text("SHOW server_version"))
            assert version.startswith("16.")
            print(f"POSTGRESQL_VERIFIED={version}")
            existing = await session.get(User, "owner")
            assert existing.email == "owner@example.test"
            assert existing.session_version is None

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://ci.invalid"
        ) as client:
            await verify_queries(client, owner, 200)
            await verify_queries(client, other, 200)
            mutation = await client.patch(
                "/api/admin/users/owner/password",
                json={"password": _NEW_PASSWORD},
                headers=admin,
            )
            assert mutation.status_code == 204
            assert graph.calls == 4
            await verify_queries(client, owner, 401)
            assert graph.calls == 4
            await verify_queries(client, other, 200)

            def login(password):
                return client.post(
                    "/api/auth/login",
                    json={"email": "owner@example.test", "password": password},
                )

            assert (await login(_OLD_PASSWORD)).status_code == 401
            current = await login(_NEW_PASSWORD)
            assert current.status_code == 200
            await verify_queries(client, headers(current.json()["access_token"]), 200)
        print("POSTGRESQL_SESSION_CONTRACT=PASS")
    assert main.app.state.graph is None
