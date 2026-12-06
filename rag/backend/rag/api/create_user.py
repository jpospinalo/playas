"""Crea una cuenta de desarrollo en la base SQLite local de ATLAS."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys

from pydantic import ValidationError
from sqlalchemy import func, make_url, select, text
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from rag.api.models import User
from rag.api.passwords import hash_password_async
from rag.api.schemas import CreateUserRequest


async def _create_sqlite_user(payload: CreateUserRequest, role: str) -> bool:
    from rag.api.database import async_session_factory, engine, init_db

    try:
        await init_db()
        password_hash = await hash_password_async(payload.password)
        async with async_session_factory() as session:
            # Serializa la comprobación e inserción, sin retener el bloqueo durante bcrypt.
            await session.execute(text("BEGIN IMMEDIATE"))
            existing = await session.scalar(
                select(User.id).where(func.lower(User.email) == payload.email)
            )
            if existing is not None:
                return False
            session.add(
                User(
                    email=payload.email,
                    password_hash=password_hash,
                    display_name=payload.displayName,
                    role=role,
                )
            )
            await session.commit()
            return True
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--role", choices=("user", "admin", "super-admin"), default="user")
    parser.add_argument("--name")
    args = parser.parse_args(argv)

    from rag.config import DATABASE_URL

    try:
        url = make_url(DATABASE_URL)
    except ArgumentError:
        print("DATABASE_URL inválida.", file=sys.stderr)
        return 1
    if (
        url.get_backend_name() != "sqlite"
        or url.database in (None, "", ":memory:")
        or "uri" in url.query
    ):
        print("create_user requiere SQLite local en archivo (DATABASE_URL).", file=sys.stderr)
        return 1

    email = args.email.strip().lower()
    local, separator, domain = email.partition("@")
    if not separator or not local or not domain or "@" in domain or any(c.isspace() for c in email):
        print("Correo inválido.", file=sys.stderr)
        return 1
    password = os.environ.get("ATLAS_NEW_USER_PASSWORD") or getpass.getpass("Contraseña: ")
    try:
        payload = CreateUserRequest(email=email, password=password, displayName=args.name)
    except ValidationError:
        print("Correo, contraseña o nombre inválidos según los límites de la API.", file=sys.stderr)
        return 1

    try:
        created = asyncio.run(_create_sqlite_user(payload, args.role))
    except (OSError, SQLAlchemyError) as exc:
        print(f"No se pudo crear la cuenta SQLite ({type(exc).__name__}).", file=sys.stderr)
        return 1
    if not created:
        print("La cuenta ya está registrada.", file=sys.stderr)
        return 1
    print(f"Cuenta creada: {email} ({args.role})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
