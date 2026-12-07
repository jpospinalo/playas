"""Dependencias de autenticación FastAPI basadas en JWT propio.

Tres niveles de protección:
- get_optional_user  → token opcional; retorna None si no hay token
- get_current_user   → token obligatorio; lanza 401 si no hay token válido
- require_admin      → token obligatorio + rol admin/super-admin en el payload
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.database import get_session
from rag.api.models import User
from rag.config import JWT_ADMIN_EXPIRE_MINUTES as _ADMIN_SESSION_MAX_MINUTES
from rag.config import JWT_ALGORITHM as _ALGORITHM
from rag.config import JWT_EXPIRE_MINUTES as _EXPIRE_MINUTES
from rag.config import JWT_SESSION_MAX_MINUTES as _SESSION_MAX_MINUTES

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)


def _secret() -> str:
    value = os.getenv("JWT_SECRET_KEY", "").strip()
    if not value or value == "dev-secret-change-me-in-production":
        raise RuntimeError("JWT_SECRET_KEY debe configurarse con un valor seguro.")
    return value


def create_access_token(
    user_id: str,
    email: str,
    role: str,
    session_version: str | None = None,
    expire_minutes: int | None = None,
    auth_time: datetime | None = None,
) -> str:
    """Genera un JWT firmado con los datos del usuario.

    ``expire_minutes`` permite una vigencia distinta de la general.
    ``auth_time`` es el momento del login original (claim ``auth_time``);
    si se indica, la vigencia nunca supera el tope de sesión de ``role``
    contado desde ese instante (RP-02).
    """
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=expire_minutes or _EXPIRE_MINUTES)
    payload: dict = {"sub": user_id, "email": email, "role": role, "iat": now}
    if auth_time is not None:
        expires_at = min(expires_at, session_deadline(auth_time, role))
        payload["auth_time"] = int(auth_time.timestamp())
    payload["exp"] = expires_at
    if session_version is not None:
        payload["sv"] = session_version
    return jwt.encode(payload, _secret(), algorithm=_ALGORITHM)


def session_deadline(auth_time: datetime, role: str) -> datetime:
    """Último instante en que una sesión iniciada en ``auth_time`` es válida.

    Tope absoluto (RP-02, RNF-ADM-06): renovar el token no lo extiende.
    """
    max_minutes = _ADMIN_SESSION_MAX_MINUTES if role == "admin" else _SESSION_MAX_MINUTES
    return auth_time + timedelta(minutes=max_minutes)


def token_auth_time(payload: dict) -> datetime:
    """Momento del login original de un token ya validado.

    Los tokens emitidos antes de RP-02 no traen ``auth_time``; para ellos se
    usa ``iat``, que es el mismo instante porque nunca se renovaban.
    """
    raw = payload.get("auth_time", payload["iat"])
    return datetime.fromtimestamp(int(raw), UTC)


def _decode(token: str) -> dict:
    try:
        return jwt.decode(
            token,
            _secret(),
            algorithms=[_ALGORITHM],
            options={"require": ["sub", "email", "role", "iat", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token expirado.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de autenticación inválido.",
        ) from exc


async def get_optional_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict | None:
    """Retorna el payload del JWT si está presente y es válido; None si no hay token."""
    if creds is None:
        return None
    return _decode(creds.credentials)


async def get_current_user(
    user: dict | None = Depends(get_optional_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Requiere autenticación y refresca identidad/rol desde la base de datos.

    A4.2 — antes abría su PROPIA sesión (``async with
    database.async_session_factory() as session``), independiente de
    cualquier sesión que el endpoint mismo pidiera vía ``Depends(get_session)``:
    dos conexiones/sesiones por solicitud en cualquier endpoint protegido que
    también usara la base de datos (todos los de ``routes/admin.py``,
    ``routes/conversations.py``, ``routes/feedback.py``). Ahora declara
    ``session`` como una dependencia más — FastAPI resuelve cada dependencia
    UNA sola vez por solicitud y cachea el resultado (``use_cache=True`` es
    el default de ``Depends``), así que si el propio endpoint también declara
    ``Depends(get_session)`` recibe la MISMA instancia de sesión que ya usó
    esta función, no una segunda. No se crea una sesión global ni se
    comparte una ``AsyncSession`` entre solicitudes distintas: cada solicitud
    sigue teniendo su propia sesión vía el generador de ``get_session``, que
    FastAPI cierra al terminar la solicitud como siempre.
    """
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Se requiere autenticación para este endpoint.",
        )
    db_user = await session.get(User, user["sub"])
    if db_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no encontrado.",
        )
    # Un token anterior a esta función solo es válido mientras la cuenta no haya rotado su versión.
    if user.get("sv") != db_user.session_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sesión expirada.")
    # Cuenta desactivada por un admin (RF-ADM-05): un token vigente deja de
    # servir de inmediato, mismo mensaje que la invalidación por versión de
    # sesión — no se distingue el motivo al cliente.
    if not db_user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sesión expirada.")
    return {
        **user,
        "email": db_user.email,
        "display_name": db_user.display_name,
        "user_type": db_user.user_type,
        "role": db_user.role,
    }


async def require_admin(
    user: dict = Depends(get_current_user),
) -> dict:
    """Requiere el rol admin vigente en la base de datos.

    Una sola cuenta con rol ``admin`` (decidido en
    ``rag/docs/REQUIREMENTS.md`` §8): ``super-admin`` queda retirado, aunque
    una fila existente con ese valor todavía pueda estar en la base — ya no
    pasa este control.
    """
    role = user["role"]
    if role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acceso denegado.",
        )
    return {**user, "role": role}
