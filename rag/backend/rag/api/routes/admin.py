"""Endpoints del panel de administración.

Solo accesibles para usuarios con rol 'admin' (única cuenta; ver
rag/docs/REQUIREMENTS.md §8 — "super-admin" queda retirado).

  GET  /api/admin/feedback          — lista paginada de TODAS las conversaciones
                                       (calificadas o no), con filtro por usuario
  GET  /api/admin/message-feedback  — lista paginada de TODOS los mensajes de
                                       asistente (calificados o no), con filtro
                                       por usuario
  GET  /api/admin/users             — lista paginada de usuarios, con búsqueda y filtros
  POST /api/admin/users             — crea usuario (rol 'user')
  PATCH /api/admin/users/{uid}/password — cambia contraseña (no la de la cuenta admin)
  PATCH /api/admin/users/{uid}/status — desactiva o reactiva una cuenta 'user'
  POST  /api/admin/users/{uid}/close-sessions — cierra sesiones de una cuenta 'user'
  GET  /api/admin/users/{uid}/conversations — lista TODAS las conversaciones de un usuario
  GET  /api/admin/users/{uid}/conversations/{conversation_id}/messages — lee sus mensajes (se audita)
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import ColumnElement, Select, case, func, literal, select, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from rag.api.auth import require_admin
from rag.api.database import get_session
from rag.api.models import AdminAuditLog, Conversation, Feedback, Message, MessageFeedback, User
from rag.api.passwords import hash_password_async
from rag.api.schemas import (
    AdminConversationItem,
    AdminConversationsResponse,
    AdminFeedbackItem,
    AdminFeedbackResponse,
    AdminMessageFeedbackItem,
    AdminMessageFeedbackResponse,
    AdminMessageItem,
    AdminUserItem,
    AdminUsersResponse,
    CreateUserRequest,
    MessageFeedbackRatings,
    RatingDimensions,
    RatingDimensionsFloat,
    UpdatePasswordRequest,
    UpdateUserStatusRequest,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])

# Pares acento→base usados por _fold() para que la búsqueda de usuarios
# (RF-ADM-02) no distinga tildes, encadenando REPLACE — portable entre
# SQLite (tests) y PostgreSQL sin extensiones como unaccent.
_ACCENT_FOLDS = (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n"))


def _fold(expr: ColumnElement[str] | InstrumentedAttribute[str]) -> ColumnElement[str]:
    """Pliega a minúsculas sin tildes, para comparar o buscar sin distinguirlas."""
    folded = func.lower(expr)
    for accented, base in _ACCENT_FOLDS:
        folded = func.replace(folded, accented, base)
    return folded


def _like_needle(q: str) -> str:
    """Pliega y escapa el término de búsqueda para un LIKE seguro (ver _fold()).

    Escapa ``\\``, ``%`` y ``_`` para que un usuario que busque un email con
    guion bajo no lo vea tratado como comodín de un solo carácter.
    """
    folded = q.lower()
    for accented, base in _ACCENT_FOLDS:
        folded = folded.replace(accented, base)
    escaped = folded.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _client_ip(request: Request) -> str | None:
    """IP de la conexión TCP directa; nunca X-Forwarded-For sin política de proxy."""
    return request.client.host if request.client else None


def _record_audit(
    session: AsyncSession,
    *,
    actor: dict,
    target: User,
    action: str,
    before: dict | None,
    after: dict | None,
    request: Request,
) -> None:
    """Agrega la fila de auditoría a la sesión; se confirma con el commit del llamador."""
    session.add(
        AdminAuditLog(
            actor_user_id=actor["sub"],
            actor_email=actor["email"],
            target_user_id=target.id,
            target_email=target.email,
            action=action,
            before_value=before,
            after_value=after,
            ip_address=_client_ip(request),
        )
    )


def _parse_date_filter_utc(value: str, field_name: str) -> datetime:
    """Convierte un filtro de fecha ISO 8601 a un ``datetime`` consciente de UTC.

    Si ``value`` incluye información de huso horario, se convierte el
    instante a UTC preservando su valor real (equivalente a
    ``astimezone(UTC)``) en lugar de sobrescribir el offset original. Si
    ``value`` no incluye huso horario, se asume UTC — comportamiento
    documentado para valores ambiguos, no una conversión real.
    """
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(422, f"{field_name} inválido: {value!r}") from exc
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@router.get("/feedback", response_model=AdminFeedbackResponse)
async def list_feedback(
    page: int = Query(default=1, ge=1, description="Número de página"),
    page_size: int = Query(default=20, ge=1, le=100, description="Ítems por página"),
    q: str | None = Query(default=None, description="Busca por email del usuario"),
    min_overall: int | None = Query(default=None, ge=1, le=5),
    max_overall: int | None = Query(default=None, ge=1, le=5),
    start_date: str | None = Query(default=None, description="ISO 8601 — fecha mínima"),
    end_date: str | None = Query(default=None, description="ISO 8601 — fecha máxima"),
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> AdminFeedbackResponse:
    """Lista TODAS las conversaciones (RF-ADM-09), calificadas o no, ordenadas
    por fecha descendente.

    No se maneja únicamente desde `Conversation`: `Feedback.conversation_id`
    es opcional (feedback general enviado sin conversación activa — ver
    `FeedbackRequest` en `schemas.py`), así que la consulta es una UNION de
    dos partes con las mismas columnas:

    - Lado A: cada `Conversation`, con la ÚLTIMA `Feedback` que la referencia
      (si alguna) — `Feedback.conversation_id` no es único, nada impide dos
      envíos para la misma conversación, de ahí la subconsulta correlacionada
      que elige solo la más reciente.
    - Lado B: cada `Feedback` sin conversación (`conversation_id IS NULL`),
      que de otro modo no tendría ninguna fila de `Conversation` de la que
      colgar y desaparecería de esta vista.

    Filtros, conteo, agregación y paginación se aplican todos sobre la UNION
    ya construida (`combined`), no sobre las tablas base — mismo patrón A4.1
    de "mismas condiciones `where` en las tres consultas" que el resto del
    archivo, extendido a la subconsulta. Las dimensiones de calificación NO
    usan `coalesce(..., 0)`: una fila sin feedback debe dar NULL (y por tanto
    `rated=False`), no una calificación de 0 — así `min_overall`/`max_overall`
    no confunden "sin calificar" con "calificación 0" (de ahí el
    `combined.c.rated.is_(True)` agregado a las condiciones cuando cualquiera
    de los dos se usa).
    """
    latest_feedback_id = (
        select(Feedback.id)
        .where(Feedback.conversation_id == Conversation.id)
        .order_by(Feedback.created_at.desc(), Feedback.id.desc())
        .limit(1)
        .correlate(Conversation)
        .scalar_subquery()
    )
    dims = ["tone", "length", "usability", "overall"]
    stmt_a = (
        select(
            Conversation.id.label("id"),
            Conversation.user_id.label("user_id"),
            User.email.label("user_email"),
            Conversation.title.label("conversation_title"),
            case((Feedback.id.isnot(None), True), else_=False).label("rated"),
            Feedback.comment.label("comment"),
            Conversation.created_at.label("created_at"),
            *(Feedback.ratings[d].as_integer().label(d) for d in dims),
        )
        .join(User, User.id == Conversation.user_id)
        .outerjoin(Feedback, Feedback.id == latest_feedback_id)
    )
    stmt_b = select(
        Feedback.id.label("id"),
        Feedback.user_id.label("user_id"),
        Feedback.user_email.label("user_email"),
        Feedback.conversation_title.label("conversation_title"),
        literal(True).label("rated"),
        Feedback.comment.label("comment"),
        Feedback.created_at.label("created_at"),
        *(Feedback.ratings[d].as_integer().label(d) for d in dims),
    ).where(Feedback.conversation_id.is_(None))
    combined = union_all(stmt_a, stmt_b).subquery("combined_conversations")

    conditions: list[ColumnElement[bool]] = []
    if q and q.strip():
        needle = _like_needle(q.strip())
        conditions.append(_fold(combined.c.user_email).like(needle, escape="\\"))
    if start_date:
        dt = _parse_date_filter_utc(start_date, "start_date")
        conditions.append(combined.c.created_at >= dt)
    if end_date:
        dt = _parse_date_filter_utc(end_date, "end_date")
        conditions.append(combined.c.created_at <= dt)
    if min_overall is not None or max_overall is not None:
        conditions.append(combined.c.rated.is_(True))
    if min_overall is not None:
        conditions.append(combined.c.overall >= min_overall)
    if max_overall is not None:
        conditions.append(combined.c.overall <= max_overall)

    total = (
        await session.execute(select(func.count()).select_from(combined).where(*conditions))
    ).scalar_one()
    rated_total = (
        await session.execute(
            select(func.count())
            .select_from(combined)
            .where(*conditions, combined.c.rated.is_(True))
        )
    ).scalar_one()

    agg_columns = []
    for d in dims:
        col = combined.c[d]
        valid_expr = case((col.between(1, 5), col), else_=0)
        agg_columns.append(func.sum(valid_expr).label(f"sum_{d}"))
        for v in range(1, 6):
            agg_columns.append(func.count().filter(col == v).label(f"{d}_{v}"))
    agg_row = (
        await session.execute(
            select(*agg_columns)
            .select_from(combined)
            .where(*conditions, combined.c.rated.is_(True))
        )
    ).one()

    sums = {d: (getattr(agg_row, f"sum_{d}") or 0) for d in dims}
    distributions: dict[str, dict[str, int]] = {
        d: {str(v): (getattr(agg_row, f"{d}_{v}") or 0) for v in range(1, 6)} for d in dims
    }
    avg_ratings = RatingDimensionsFloat(
        **{d: round(sums[d] / rated_total, 2) if rated_total > 0 else 0.0 for d in dims}
    )

    # C5 — mismo desempate estable por `id` que el resto del archivo.
    page_stmt = (
        select(combined)
        .where(*conditions)
        .order_by(combined.c.created_at.desc(), combined.c.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    rows = (await session.execute(page_stmt)).all()
    items = [
        AdminFeedbackItem(
            id=row.id,
            userId=row.user_id,
            userEmail=row.user_email,
            rated=bool(row.rated),
            ratings=(
                RatingDimensions(
                    tone=row.tone, length=row.length, usability=row.usability, overall=row.overall
                )
                if row.rated
                else None
            ),
            comment=row.comment if row.rated else None,
            conversationTitle=row.conversation_title,
            createdAt=row.created_at.isoformat() if row.created_at else "",
        )
        for row in rows
    ]

    return AdminFeedbackResponse(
        items=items,
        total=total,
        ratedTotal=rated_total,
        avg_ratings=avg_ratings,
        distributions=distributions,
    )


@router.get("/message-feedback", response_model=AdminMessageFeedbackResponse)
async def list_message_feedback(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    q: str | None = Query(default=None, description="Busca por email del usuario"),
    min_pertinence: int | None = Query(default=None, ge=1, le=5),
    max_pertinence: int | None = Query(default=None, ge=1, le=5),
    min_accuracy: int | None = Query(default=None, ge=1, le=5),
    max_accuracy: int | None = Query(default=None, ge=1, le=5),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> AdminMessageFeedbackResponse:
    """Lista TODOS los mensajes de asistente (RF-ADM-09), calificados o no,
    ordenados por fecha descendente.

    A diferencia de `list_feedback`, no hace falta una UNION:
    `MessageFeedbackRequest.conversation_id`/`.message_id` son obligatorios y
    se validan contra un `Message` real antes de guardar
    (`_validate_message_feedback_target` en `routes/feedback.py`, exige
    además `role == "assistant"`) — todo `MessageFeedback` real cuelga de un
    `Message` real, así que `Message` (filtrado a `role == "assistant"`) basta
    como tabla base, con `MessageFeedback` en `LEFT JOIN` por `message_id`
    (relación 0-o-1 garantizada por el índice único
    `uq_message_feedback_user_message`).
    """
    conditions: list[ColumnElement[bool]] = [Message.role == "assistant"]
    if q and q.strip():
        needle = _like_needle(q.strip())
        conditions.append(_fold(User.email).like(needle, escape="\\"))
    if start_date:
        dt = _parse_date_filter_utc(start_date, "start_date")
        conditions.append(Message.created_at >= dt)
    if end_date:
        dt = _parse_date_filter_utc(end_date, "end_date")
        conditions.append(Message.created_at <= dt)
    if (
        min_pertinence is not None
        or max_pertinence is not None
        or min_accuracy is not None
        or max_accuracy is not None
    ):
        conditions.append(MessageFeedback.id.isnot(None))
    pertinence_expr = MessageFeedback.ratings["pertinence"].as_integer()
    accuracy_expr = MessageFeedback.ratings["accuracy"].as_integer()
    if min_pertinence is not None:
        conditions.append(pertinence_expr >= min_pertinence)
    if max_pertinence is not None:
        conditions.append(pertinence_expr <= max_pertinence)
    if min_accuracy is not None:
        conditions.append(accuracy_expr >= min_accuracy)
    if max_accuracy is not None:
        conditions.append(accuracy_expr <= max_accuracy)

    def _base_select(*columns: Any) -> Select:
        return (
            select(*columns)
            .select_from(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(User, User.id == Conversation.user_id)
            .outerjoin(MessageFeedback, MessageFeedback.message_id == Message.id)
            .where(*conditions)
        )

    total = (await session.execute(_base_select(func.count(Message.id)))).scalar_one()
    rated_total = (
        await session.execute(
            _base_select(func.count(Message.id)).where(MessageFeedback.id.isnot(None))
        )
    ).scalar_one()

    msg_dims = ["pertinence", "accuracy"]
    agg_columns = []
    for d in msg_dims:
        dim_expr = MessageFeedback.ratings[d].as_integer()
        valid_expr = case((dim_expr.between(1, 5), dim_expr), else_=0)
        agg_columns.append(func.sum(valid_expr).label(f"sum_{d}"))
        for v in range(1, 6):
            agg_columns.append(func.count().filter(dim_expr == v).label(f"{d}_{v}"))
    agg_row = (
        await session.execute(_base_select(*agg_columns).where(MessageFeedback.id.isnot(None)))
    ).one()

    sums = {d: (getattr(agg_row, f"sum_{d}") or 0) for d in msg_dims}
    distributions: dict[str, dict[str, int]] = {
        d: {str(v): (getattr(agg_row, f"{d}_{v}") or 0) for v in range(1, 6)} for d in msg_dims
    }
    avg_ratings = {d: round(sums[d] / rated_total, 2) if rated_total > 0 else 0.0 for d in msg_dims}

    # C5 — mismo desempate estable que en list_feedback (ver comentario ahí).
    page_stmt = (
        _base_select(Message, Conversation.user_id, User.email, MessageFeedback)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    rows = (await session.execute(page_stmt)).all()
    items = [
        AdminMessageFeedbackItem(
            id=msg.id,
            userId=conv_user_id,
            userEmail=email,
            conversationId=msg.conversation_id,
            rated=mf is not None,
            ratings=(
                MessageFeedbackRatings(
                    pertinence=(mf.ratings or {}).get("pertinence", 0),
                    accuracy=(mf.ratings or {}).get("accuracy", 0),
                )
                if mf is not None
                else None
            ),
            expectedAnswer=mf.expected_answer if mf is not None else None,
            createdAt=msg.created_at.isoformat() if msg.created_at else "",
        )
        for msg, conv_user_id, email, mf in rows
    ]

    return AdminMessageFeedbackResponse(
        items=items,
        total=total,
        ratedTotal=rated_total,
        avg_ratings=avg_ratings,
        distributions=distributions,
    )


@router.get("/users", response_model=AdminUsersResponse)
async def list_users(
    page: int = Query(default=1, ge=1, description="Número de página"),
    page_size: int = Query(default=20, ge=1, le=100, description="Ítems por página"),
    q: str | None = Query(
        default=None, description="Busca en email y nombre, sin mayúsculas/tildes"
    ),
    role: str | None = Query(default=None, description="Filtra por rol exacto"),
    status_filter: str | None = Query(
        default=None, alias="status", description="'active' o 'inactive'"
    ),
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> AdminUsersResponse:
    """Lista usuarios paginados, con búsqueda por email/nombre y filtros de rol y estado.

    RF-ADM-02/RNF-ADM-09 — filtrado, conteo y paginación en SQL, no en el
    cliente; mismo patrón que ``list_feedback`` (conteo y página comparten
    las mismas condiciones ``where``, desempate estable por ``id``).
    """
    conditions: list[ColumnElement[bool]] = []
    if q and q.strip():
        needle = _like_needle(q.strip())
        conditions.append(
            _fold(User.email).like(needle, escape="\\")
            | _fold(func.coalesce(User.display_name, "")).like(needle, escape="\\")
        )
    if role:
        conditions.append(User.role == role)
    if status_filter == "active":
        conditions.append(User.is_active.is_(True))
    elif status_filter == "inactive":
        conditions.append(User.is_active.is_(False))

    total = (
        await session.execute(select(func.count()).select_from(User).where(*conditions))
    ).scalar_one()

    page_stmt = (
        select(User)
        .where(*conditions)
        .order_by(User.created_at.desc(), User.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    users = (await session.execute(page_stmt)).scalars().all()
    items = [
        AdminUserItem(
            uid=u.id,
            email=u.email,
            displayName=u.display_name,
            role=u.role,
            isActive=u.is_active,
            createdAt=u.created_at.isoformat() if u.created_at else "",
        )
        for u in users
    ]
    return AdminUsersResponse(items=items, total=total)


@router.post("/users", response_model=AdminUserItem, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: CreateUserRequest,
    request: Request,
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> AdminUserItem:
    """Crea una cuenta con rol 'user'. No envía email de verificación."""
    normalized_email = payload.email.strip().lower()
    existing = await session.execute(select(User).where(func.lower(User.email) == normalized_email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ese email ya está registrado.",
        )
    password_hash = await hash_password_async(payload.password)
    user = User(
        id=str(uuid.uuid4()),
        email=normalized_email,
        password_hash=password_hash,
        display_name=payload.displayName,
        role="user",
        created_at=datetime.now(UTC),
    )
    session.add(user)
    _record_audit(
        session,
        actor=_admin,
        target=user,
        action="create_user",
        before=None,
        after={"email": user.email, "role": user.role},
        request=request,
    )
    try:
        await session.commit()
    except IntegrityError:
        # Misma condición de carrera que en el registro público (ver
        # routes/auth.py:register): la comprobación de existencia de arriba no
        # es atómica con este commit. Se revierte y se confirma si el email ya
        # existe antes de relanzar cualquier otro error de integridad.
        await session.rollback()
        existing_after_race = await session.execute(
            select(User).where(func.lower(User.email) == normalized_email)
        )
        if existing_after_race.scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ese email ya está registrado.",
            ) from None
        raise
    return AdminUserItem(
        uid=user.id,
        email=user.email,
        displayName=user.display_name,
        role=user.role,
        isActive=user.is_active,
        createdAt=user.created_at.isoformat(),
    )


@router.patch("/users/{uid}/password", status_code=status.HTTP_204_NO_CONTENT)
async def update_user_password(
    uid: str,
    payload: UpdatePasswordRequest,
    request: Request,
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Cambia la contraseña e invalida las sesiones anteriores del usuario.

    RF-ADM-04 — excluye la cuenta admin: el panel solo actúa sobre cuentas
    `user` (RNF-ADM-02/03 en rag/docs/REQUIREMENTS.md §8.3); restablecer la
    contraseña de la propia cuenta admin se hace con el comando de consola
    `create-admin` (RNF-ADM-05), no desde aquí.
    """
    user = await session.get(User, uid)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado.")
    if user.role != "user":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Acceso denegado.")
    user.password_hash = await hash_password_async(payload.password)
    user.session_version = str(uuid.uuid4())
    _record_audit(
        session,
        actor=_admin,
        target=user,
        action="reset_password",
        before=None,
        after=None,
        request=request,
    )
    await session.commit()


@router.patch("/users/{uid}/status", response_model=AdminUserItem)
async def update_user_status(
    uid: str,
    payload: UpdateUserStatusRequest,
    request: Request,
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> AdminUserItem:
    """Desactiva o reactiva una cuenta `user` (RF-ADM-05).

    Al desactivar, además rota `session_version`: así un token emitido
    ANTES de la desactivación sigue sin servir incluso después de una
    reactivación posterior (la reactivación no vuelve a rotarla).
    """
    user = await session.get(User, uid)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado.")
    if user.role != "user":
        # Cubre tanto la autodesactivación del admin (RNF-ADM-02) como
        # cualquier otra cuenta no "user".
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Acceso denegado.")
    before_active = user.is_active
    user.is_active = payload.isActive
    if not payload.isActive:
        user.session_version = str(uuid.uuid4())
    _record_audit(
        session,
        actor=_admin,
        target=user,
        action="deactivate_user" if not payload.isActive else "reactivate_user",
        before={"isActive": before_active},
        after={"isActive": user.is_active},
        request=request,
    )
    await session.commit()
    return AdminUserItem(
        uid=user.id,
        email=user.email,
        displayName=user.display_name,
        role=user.role,
        isActive=user.is_active,
        createdAt=user.created_at.isoformat() if user.created_at else "",
    )


@router.post("/users/{uid}/close-sessions", status_code=status.HTTP_204_NO_CONTENT)
async def close_user_sessions(
    uid: str,
    request: Request,
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Cierra las sesiones de una cuenta `user` sin cambiar su contraseña (RF-ADM-07)."""
    user = await session.get(User, uid)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado.")
    if user.role != "user":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Acceso denegado.")
    user.session_version = str(uuid.uuid4())
    _record_audit(
        session,
        actor=_admin,
        target=user,
        action="close_sessions",
        before=None,
        after=None,
        request=request,
    )
    await session.commit()


@router.get("/users/{uid}/conversations", response_model=AdminConversationsResponse)
async def list_user_conversations(
    uid: str,
    page: int = Query(default=1, ge=1, description="Número de página"),
    page_size: int = Query(default=20, ge=1, le=100, description="Ítems por página"),
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> AdminConversationsResponse:
    """Lista TODAS las conversaciones de un usuario, no solo las que tienen
    feedback (RF-ADM-08 en rag/docs/REQUIREMENTS.md §8). Solo metadatos
    (título, fechas, conteo de mensajes): no se audita, igual que `list_users`.
    """
    user = await session.get(User, uid)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado.")

    conditions: list[ColumnElement[bool]] = [Conversation.user_id == uid]
    total = (
        await session.execute(select(func.count()).select_from(Conversation).where(*conditions))
    ).scalar_one()

    # Mismo desempate estable por `id` que el resto del archivo (ver C5 en
    # list_feedback): sin él, el orden entre filas con el mismo `updated_at`
    # no está garantizado entre páginas consecutivas.
    page_stmt = (
        select(Conversation)
        .where(*conditions)
        .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    convs = (await session.execute(page_stmt)).scalars().all()
    items = [
        AdminConversationItem(
            id=c.id,
            title=c.title,
            createdAt=c.created_at.isoformat() if c.created_at else "",
            updatedAt=c.updated_at.isoformat() if c.updated_at else "",
            messageCount=c.message_count,
        )
        for c in convs
    ]
    return AdminConversationsResponse(items=items, total=total)


@router.get(
    "/users/{uid}/conversations/{conversation_id}/messages",
    response_model=list[AdminMessageItem],
)
async def view_user_conversation_messages(
    uid: str,
    conversation_id: str,
    request: Request,
    _admin: dict = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> list[AdminMessageItem]:
    """Lee los mensajes de una conversación ajena, en modo solo lectura
    (RF-ADM-08). A diferencia de listar conversaciones, esto expone
    contenido privado de otra persona: cada lectura exitosa se audita
    (RNF-ADM-04), sin deduplicar — leer la misma conversación dos veces
    agrega dos filas.
    """
    user = await session.get(User, uid)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado.")
    conv = await session.get(Conversation, conversation_id)
    if conv is None or conv.user_id != uid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada."
        )

    result = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at, Message.id)
    )
    messages = result.scalars().all()
    _record_audit(
        session,
        actor=_admin,
        target=user,
        action="view_conversation",
        before=None,
        after={"conversationId": conversation_id},
        request=request,
    )
    await session.commit()
    return [
        AdminMessageItem(
            id=m.id,
            role=m.role,
            text=m.text,
            sources=m.sources,
            createdAt=m.created_at.isoformat() if m.created_at else "",
        )
        for m in messages
    ]
