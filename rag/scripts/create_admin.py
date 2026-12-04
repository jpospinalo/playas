"""Crea, sustituye o restablece la única cuenta admin (herramienta de consola).

RNF-ADM-05 (rag/docs/REQUIREMENTS.md §8.3): a propósito no hay endpoint HTTP
ni semilla por variable de entorno para esto — un endpoint de arranque
abierto sería la vía de ataque más fácil. Lo ejecuta el operador con acceso
directo a la base, desde `rag/`:

    uv run python -m scripts.create_admin admin@example.com

La contraseña se pide por entrada estándar con ``getpass`` (nunca como
argumento ni variable de entorno), para que no quede en el historial de la
shell ni sea visible en `ps`. Reutiliza la misma resolución de `.env`/
`DATABASE_URL` que el resto de la aplicación (``rag.api.database``), a
diferencia de la ruta deliberadamente aislada de
``scripts/migrate_message_feedback_unique.py``.

En una sola transacción:
  - Si el email coincide con el admin vigente: solo cambia su contraseña.
  - Si coincide con otro usuario existente: lo asciende a `admin`.
  - Si no existe ningún usuario con ese email: lo crea con rol `admin`.
En los dos últimos casos, si había un admin distinto, se degrada a `user` y
se rota su `session_version` en la MISMA transacción — nunca queda cero ni
dos admins activos. Este invariante depende de que este comando sea la
única vía para asignar el rol `admin`; no repara una base que ya tuviera más
de una cuenta admin por otra vía.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.database import async_session_factory
from rag.api.models import User
from rag.api.passwords import hash_password_async

MIN_PASSWORD_LENGTH = 8


async def create_or_replace_admin(session: AsyncSession, email: str, password: str) -> str:
    """Aplica la transición descrita en el docstring del módulo.

    Devuelve ``"password_reset"``, ``"promoted"`` o ``"created"`` según el
    caso. Un solo ``commit()`` al final de cada rama: si algo falla antes,
    no se persiste nada.
    """
    normalized = email.strip().lower()
    password_hash = await hash_password_async(password)

    current_admin = (
        (await session.execute(select(User).where(User.role == "admin"))).scalars().first()
    )
    target = (
        await session.execute(select(User).where(func.lower(User.email) == normalized))
    ).scalar_one_or_none()

    if target is not None and current_admin is not None and target.id == current_admin.id:
        target.password_hash = password_hash
        target.is_active = True
        target.session_version = str(uuid.uuid4())
        await session.commit()
        return "password_reset"

    if current_admin is not None:
        current_admin.role = "user"
        current_admin.session_version = str(uuid.uuid4())

    if target is not None:
        target.role = "admin"
        target.password_hash = password_hash
        target.is_active = True
        target.session_version = str(uuid.uuid4())
        outcome = "promoted"
    else:
        session.add(
            User(
                id=str(uuid.uuid4()),
                email=normalized,
                password_hash=password_hash,
                role="admin",
                is_active=True,
                created_at=datetime.now(UTC),
            )
        )
        outcome = "created"

    await session.commit()
    return outcome


def _read_password() -> str:
    password = getpass.getpass("Nueva contraseña (mínimo 8 caracteres): ")
    confirm = getpass.getpass("Confirmar contraseña: ")
    if password != confirm:
        raise ValueError("Las contraseñas no coinciden.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres.")
    return password


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email", help="Email de la cuenta admin a crear, sustituir o resetear")
    args = parser.parse_args(argv)
    email = args.email.strip()
    if not email or "@" not in email:
        print("Email inválido.", file=sys.stderr)
        return 2

    try:
        password = _read_password()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    async def run() -> str:
        async with async_session_factory() as session:
            return await create_or_replace_admin(session, email, password)

    try:
        outcome = asyncio.run(run())
    except Exception as exc:
        # Errores de base de datos pueden incluir el DSN o SQL: nunca se imprimen.
        print(f"create_admin_failed error_type={type(exc).__name__}", file=sys.stderr)
        return 1

    print(f"ok outcome={outcome} email={email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
