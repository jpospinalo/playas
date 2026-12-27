from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from rag.api.alb_proxy import AlbClientAddressMiddleware, alb_proxy_networks
from rag.api.rate_limit import SlidingWindowRateLimiter
from rag.api.routes import auth


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(AlbClientAddressMiddleware, networks=alb_proxy_networks("10.0.10.0/24"))
    app.include_router(auth.router)

    @app.get("/peer")
    def peer(request: Request) -> str | None:
        return request.client.host if request.client else None

    return app


@pytest.mark.anyio
async def test_login_limit_uses_distinct_addresses_from_same_alb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _app()
    session = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: None))
    )
    app.dependency_overrides[auth.get_session] = lambda: session
    monkeypatch.setattr(auth, "verify_password_async", AsyncMock(return_value=False))
    monkeypatch.setattr(
        auth,
        "login_rate_limiter",
        SlidingWindowRateLimiter(mode="enforce", max_requests=1, window_seconds=300),
    )
    transport = ASGITransport(app=app, client=("10.0.10.5", 4242))
    payload = {"email": "test@example.com", "password": "synthetic-password"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        before = await client.post(
            "/api/auth/login", json=payload, headers={"x-forwarded-for": "192.0.2.1"}
        )
        limited = await client.post(
            "/api/auth/login", json=payload, headers={"x-forwarded-for": "192.0.2.1"}
        )
        independent = await client.post(
            "/api/auth/login", json=payload, headers={"x-forwarded-for": "192.0.2.2"}
        )
    assert [before.status_code, limited.status_code, independent.status_code] == [401, 429, 401]
    assert "retry-after" in limited.headers


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("peer", "xff", "expected"),
    [
        ("10.0.20.5", ["192.0.2.1"], "10.0.20.5"),
        ("10.0.10.5", ["192.0.2.1, 10.0.10.8"], "10.0.10.8"),
        ("10.0.10.5", ["192.0.2.1", "192.0.2.2"], "10.0.10.5"),
        ("10.0.10.5", ["192.0.2.1, inválido"], "10.0.10.5"),
        ("10.0.10.5", [], "10.0.10.5"),
        ("10.0.10.5", ["2001:db8::1"], "2001:db8::1"),
    ],
)
async def test_alb_address_uses_only_a_valid_last_hop(
    peer: str,
    xff: list[str],
    expected: str,
) -> None:
    transport = ASGITransport(app=_app(), client=(peer, 4242))
    headers = [(b"x-forwarded-for", value.encode()) for value in xff]
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/peer", headers=headers)
    assert response.json() == expected


@pytest.mark.parametrize("value", ["*", "0.0.0.0/0", "::/0"])
def test_alb_refuses_a_wildcard_proxy_network(value: str) -> None:
    with pytest.raises(ValueError):
        alb_proxy_networks(value)
