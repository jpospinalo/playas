"""Contratos de arranque y autenticación sobre una base local desechable."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2] / "backend"
EMAIL = "ana@ejemplo.test"
PASSWORD = "clave-local-sintetica"
CLI = ("-m", "rag.api.create_user", "--email")


def _run(
    directory: Path,
    *arguments: str,
    database_url: str | None = None,
    password: str = PASSWORD,
) -> subprocess.CompletedProcess[str]:
    env_file = directory / "test.env"
    env_file.write_text("JWT_SECRET_KEY=clave-sintetica-de-al-menos-32-caracteres\n")
    env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL") if key in os.environ}
    env.update(
        PYTHONPATH=str(BACKEND),
        RAG_ENV_FILE=str(env_file),
        ATLAS_NEW_USER_PASSWORD=password,
    )
    if database_url is not None:
        env["DATABASE_URL"] = database_url
    return subprocess.run(
        [sys.executable, "-B", *arguments],
        cwd=directory,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def test_init_db_creates_default_sqlite_parent(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        "-c",
        "import asyncio; from rag.api.database import init_db; asyncio.run(init_db())",
    )

    assert result.returncode == 0, result.stderr
    with closing(sqlite3.connect(tmp_path / "data/atlas.db")) as db:
        assert db.execute("SELECT count(*) FROM users").fetchone() == (0,)


@pytest.mark.parametrize(
    "database_url",
    ["sqlite+aiosqlite:///:memory:", "sqlite+aiosqlite:///file:memdb?mode=memory&uri=true"],
)
def test_init_db_memory_needs_no_directory(tmp_path: Path, database_url: str) -> None:
    result = _run(
        tmp_path,
        "-c",
        "import asyncio; from rag.api.database import init_db; asyncio.run(init_db())",
        database_url=database_url,
    )

    assert result.returncode == 0, result.stderr
    assert [p.name for p in tmp_path.iterdir()] == ["test.env"]


def test_cli_creates_initial_account_and_supports_api_login(tmp_path: Path) -> None:
    created = _run(tmp_path, *CLI, "  Ana@Ejemplo.TEST ", "--role", "super-admin")

    assert created.returncode == 0, created.stderr
    assert EMAIL in created.stdout
    assert PASSWORD not in created.stdout + created.stderr
    existing_db = tmp_path / "data/atlas.db"
    assert existing_db.is_file()
    with closing(sqlite3.connect(existing_db)) as db:
        email, role, stored_hash = db.execute(
            "SELECT email, role, password_hash FROM users"
        ).fetchone()
    assert (email, role) == (EMAIL, "super-admin")
    assert stored_hash != PASSWORD

    login = _run(
        tmp_path,
        "-c",
        """
import asyncio
import os

import httpx
from fastapi import FastAPI
from rag.api.routes.auth import router

async def verify():
    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        password = os.environ["ATLAS_NEW_USER_PASSWORD"]
        response = await client.post("/api/auth/login", json={"email": "ana@ejemplo.test", "password": password})
        assert response.status_code == 200, response.status_code
        body = response.json()
        assert body["email"] == "ana@ejemplo.test"
        assert body["role"] == "super-admin"
        assert body["access_token"]
        closed = await client.post("/api/auth/register", json={"email": "otra@ejemplo.test", "password": password})
        assert closed.status_code == 403, closed.status_code

asyncio.run(verify())
""",
    )
    assert login.returncode == 0, login.stderr


def test_cli_rejects_case_insensitive_duplicate(tmp_path: Path) -> None:
    assert _run(tmp_path, *CLI, EMAIL).returncode == 0

    duplicate = _run(tmp_path, *CLI, EMAIL.upper(), "--role", "super-admin")

    assert duplicate.returncode == 1
    assert "ya está registrada" in duplicate.stderr
    with closing(sqlite3.connect(tmp_path / "data/atlas.db")) as db:
        assert db.execute("SELECT role FROM users").fetchall() == [("user",)]


@pytest.mark.parametrize(
    ("email", "password", "extra"),
    [
        ("correo-invalido", PASSWORD, ()),
        (EMAIL, "corta", ()),
        (EMAIL, "privada-" * 200, ()),
        (EMAIL, PASSWORD, ("--name", "x" * 121)),
    ],
)
def test_cli_rejects_invalid_input_before_creating_database(
    tmp_path: Path, email: str, password: str, extra: tuple[str, ...]
) -> None:
    result = _run(tmp_path, *CLI, email, *extra, password=password)

    assert result.returncode == 1
    assert "inválid" in result.stderr
    assert password not in result.stdout + result.stderr
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql+asyncpg://local:credencial-sintetica@localhost/atlas",
        "sqlite+aiosqlite:///:memory:",
        "sqlite+aiosqlite:///file:memdb?mode=memory&uri=true",
    ],
)
def test_cli_rejects_unsupported_database_before_importing_engine(
    tmp_path: Path, database_url: str
) -> None:
    result = _run(
        tmp_path,
        "-c",
        """
import runpy
import sys

sys.modules["rag.api.database"] = None
sys.argv = ["create_user", "--email", "ana@ejemplo.test"]
runpy.run_module("rag.api.create_user", run_name="__main__")
""",
        database_url=database_url,
    )

    assert result.returncode == 1
    assert "SQLite local en archivo" in result.stderr
    assert "Traceback" not in result.stderr
    assert database_url not in result.stdout + result.stderr
    assert not (tmp_path / "data").exists()
