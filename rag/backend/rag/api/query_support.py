"""Helpers de soporte de `api/main.py`: transformación de resultados del
grafo hacia el contrato HTTP/SSE, y construcción de config/hidratación de
mensajes para invocarlo.

`_make_config` y `_get_initial_messages` se reexportan desde `api/main.py`
porque `tests/unit/test_conversation_hydration.py` los importa desde ahí
(`from rag.api.main import _get_initial_messages, _make_config`).
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage

from rag.api.schemas import QueryRequest, SourceFragment, SourceGroup
from rag.core.territorial_scope import territorial_scope
from rag.core.tools import sanitize_replacement_chars


def _clean_answer(answer: str) -> str:
    """Limpia sufijos sin referencias y aplica el respaldo común de JSON y SSE."""
    patterns = [
        r"\s*\(fuente:[^)]+\)\s*$",
        r"\s*\((?:doc|chunk)[^)]*\)\s*$",
    ]
    for pattern in patterns:
        suffix = re.search(pattern, answer)
        if suffix and not re.search(r"\[doc\d+\]", suffix[0], re.IGNORECASE):
            answer = answer[: suffix.start()]
    return answer.strip() or "No se encontraron fragmentos relevantes en la base de conocimiento."


# Campos de metadata que pertenecen al documento (no al fragmento). El resto
# de claves se considera específico del chunk y viaja en SourceFragment.metadata.
_DOC_LEVEL_META_KEYS = (
    "doc_type",
    "norma",
    "tipo_norma",
    "anio",
    "title",
    "book_title",
    "Archivo",
    "No",
    "Corporación",
    "Radicado",
    "Magistrado ponente",
    "Tema principal",
    "Partes procesales",
    "RELACIÓN PLAYAS",
    "TEMATICA",
)


def _resolve_title(meta: dict) -> str:
    """Resuelve el título legible de un documento a partir de su metadata.

    Prioridad: ``title`` → ``book_title`` → stem del ``source`` (reemplazando
    ``_`` por espacios). Devuelve ``""`` si nada está disponible.
    """
    title = meta.get("title") or meta.get("book_title") or ""
    if title:
        return title
    source_path = meta.get("source", "")
    return Path(source_path).stem.replace("_", " ") if source_path else ""


def _clean_source_content(text: str) -> str:
    """Prepara el cuerpo seleccionado para presentarlo sin recorte adicional."""
    return (text or "").strip().replace("\n", " ")


def _docs_to_source_groups(docs: list[Document]) -> list[SourceGroup]:
    """Agrupa los documentos recuperados por archivo de origen.

    - Conserva el orden de recuperación (el primer fragmento determina la
      posición del grupo en la lista, lo que preserva "mejor score primero").
    - Asigna a cada fragmento un `index` global 1-based que coincide con los
      marcadores `[docN]` que `tools.build_context_block` inyecta en el prompt.
    - Separa los metadatos en nivel-documento (compartidos entre fragmentos del
      mismo archivo) y nivel-fragmento (sección, summary, keywords, entities).
    """
    groups: dict[str, SourceGroup] = {}
    order: list[str] = []

    for i, doc in enumerate(docs):
        # Compatibilidad con entradas históricas que contengan U+FFFD.
        # El corpus y su representación actual se describen en data/README.md.
        meta = sanitize_replacement_chars(dict(doc.metadata or {}))
        source = meta.get("source", "") or f"__unknown_{i}__"

        fragment_meta = {
            k: v for k, v in meta.items() if k not in (*_DOC_LEVEL_META_KEYS, "source")
        }
        # Publish only labels from the verified act and source registry.
        fragment_meta.pop("ambito_territorial", None)
        fragment_meta.pop("ambito_territorial_local", None)
        if meta.get("doc_type") == "normativa":
            scope = territorial_scope(meta.get("norma"), meta.get("source"))
            if scope:
                fragment_meta["ambito_territorial"] = scope.label
                fragment_meta["ambito_territorial_local"] = scope.local
        fragment = SourceFragment(
            index=i + 1,
            content=_clean_source_content(sanitize_replacement_chars(doc.page_content or "")),
            metadata=fragment_meta,
        )

        if source not in groups:
            doc_meta = {k: meta[k] for k in _DOC_LEVEL_META_KEYS if k in meta}
            groups[source] = SourceGroup(
                source=meta.get("source", ""),
                title=_resolve_title(meta),
                doc_type=meta.get("doc_type"),
                metadata=doc_meta,
                fragments=[fragment],
            )
            order.append(source)
        else:
            groups[source].fragments.append(fragment)

    return [groups[s] for s in order]


def _conversation_thread_id(user_id: str, logical_id: str) -> str:
    """Clave de checkpoint del ``MemorySaver``, aislada por usuario y conversación.

    Único punto donde se arma este formato: lo usa ``_make_config`` (para
    nuevas consultas) y ``routes/conversations.py::delete_conversation``
    (para limpiar, con el mismo ``conversation_id`` como ``logical_id``, el
    checkpoint en memoria del proceso al borrar la conversación de la base
    de datos — A3.2). Mantenerlo en un solo lugar evita que ambos puntos se
    desincronicen si el formato cambia en el futuro.
    """
    return f"user:{user_id}:conversation:{logical_id}"


def _make_config(
    user_id: str,
    conversation_id: str | None,
    thread_id: str | None,
    recursion_limit: int = 10,
) -> dict:
    """Construye una clave de checkpoint aislada por usuario y conversación."""
    logical_id = conversation_id or thread_id or str(uuid.uuid4())
    tid = _conversation_thread_id(user_id, logical_id)
    return {
        "configurable": {"thread_id": tid},
        "recursion_limit": recursion_limit,
    }


def _estimate_context_tokens(messages: list) -> int:
    """Estimación rápida de tokens en el historial (~4 chars/token).

    Solo cuenta los mensajes acumulados en state (HumanMessages + AIMessages),
    no el system prompt ni los docs del turno actual, que son overhead fijo.
    """
    total_chars = 0
    for m in messages:
        content = m.content
        if isinstance(content, str):
            total_chars += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, str):
                    total_chars += len(part)
                elif isinstance(part, dict):
                    total_chars += len(str(part.get("text", "")))
    return total_chars // 4


def _build_graph_input(request: QueryRequest, messages: list) -> dict[str, Any]:
    """Construye en un solo lugar el contrato de entrada del grafo."""
    return {
        "question": request.question,
        "standalone_question": None,
        "enriched_query": None,
        "query_route": None,
        "messages": messages,
        "sources": [],
        "doc_types": request.doc_types,
        "k": request.k,
        "k_candidates": request.k_candidates,
    }


# ── Hydration ──────────────────────────────────────────────────────────────


async def _get_initial_messages(
    graph,
    config: dict,
    conversation_id: str | None,
    question: str,
    user_id: str,
    current_message_id: str | None = None,
) -> list:
    """Devuelve los mensajes iniciales para invocar el agente.

    - Si MemorySaver tiene estado: solo añade la nueva pregunta (continuación normal).
    - Si no hay estado y hay conversation_id: carga el historial persistido.
      Con current_message_id, carga solo el prefijo anterior al mensaje actual.
    - Si no hay estado ni conversation_id: comienza conversación nueva.
    """
    if not conversation_id:
        if current_message_id:
            raise HTTPException(
                status_code=422,
                detail="current_message_id requiere conversation_id.",
            )
        return [HumanMessage(content=question)]

    from sqlalchemy import and_, case, func, or_, select
    from sqlalchemy.orm import aliased

    from rag.api.database import async_session_factory, close_session
    from rag.api.models import Conversation, Message

    session = async_session_factory()
    try:
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None or conversation.user_id != user_id:
            raise HTTPException(status_code=404, detail="Conversación no encontrada.")

        current_message = None
        if current_message_id:
            current_message = await session.get(Message, current_message_id)
            if (
                current_message is None
                or current_message.conversation_id != conversation_id
                or current_message.role != "user"
                or current_message.text.strip() != question.strip()
            ):
                raise HTTPException(
                    status_code=422,
                    detail="El mensaje actual no coincide con la conversación y la pregunta.",
                )

        state = await graph.aget_state(config)
        has_checkpoint = bool((state.values if hasattr(state, "values") else {}).get("messages"))
        if has_checkpoint:
            return [HumanMessage(content=question)]

        # A second tab can save its question while a previous answer is
        # generating. Hydrate each verified answer at its question's position.
        parent = aliased(Message)
        turn_time = func.coalesce(parent.created_at, Message.created_at)
        turn_id = func.coalesce(parent.id, Message.id)
        history_query = (
            select(Message)
            .outerjoin(
                parent,
                and_(
                    parent.id == Message.reply_to_message_id,
                    parent.conversation_id == Message.conversation_id,
                    parent.role == "user",
                ),
            )
            .where(
                Message.conversation_id == conversation_id,
                or_(
                    Message.role == "user",
                    and_(Message.role == "assistant", parent.id.is_not(None)),
                ),
            )
            .order_by(turn_time, turn_id, case((Message.role == "user", 0), else_=1), Message.id)
        )
        if current_message is not None:
            history_query = history_query.where(
                or_(
                    turn_time < current_message.created_at,
                    and_(turn_time == current_message.created_at, turn_id < current_message.id),
                )
            )
        result = await session.execute(history_query)
        msgs = result.scalars().all()
    finally:
        await close_session(session)

    history: list = []
    for msg in msgs:
        if msg.role == "user":
            history.append(HumanMessage(content=msg.text))
        elif msg.role == "assistant" and msg.reply_to_message_id is not None:
            history.append(AIMessage(content=msg.text))

    return history + [HumanMessage(content=question)]
