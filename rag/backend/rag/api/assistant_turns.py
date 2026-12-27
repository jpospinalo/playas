"""Persist a finalized answer against its owned user message."""

from datetime import UTC, datetime
from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError

from rag.api import database
from rag.api.models import Conversation, Message
from rag.api.schemas import QueryRequest, QueryResponse, SourceGroup
from rag.config import CONTEXT_LIMIT_TOKENS


async def saved_answer(request: QueryRequest, user_id: str) -> QueryResponse | None:
    if not request.current_message_id:
        return None
    async with database.turn_session() as session:
        answer = await session.scalar(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Conversation.user_id == user_id,
                Message.conversation_id == request.conversation_id,
                Message.reply_to_message_id == request.current_message_id,
                Message.role == "assistant",
            )
        )
        if answer is None:
            return None
        return QueryResponse(
            assistant_message_id=answer.id,
            answer=answer.text,
            sources=[SourceGroup.model_validate(source) for source in answer.sources or []],
            context_limit=CONTEXT_LIMIT_TOKENS,
        )


async def persist_answer(
    request: QueryRequest, user_id: str, response: QueryResponse
) -> QueryResponse:
    question_id = request.current_message_id
    conversation_id = request.conversation_id
    if not question_id or not conversation_id:
        return response

    now = datetime.now(UTC)
    async with database.turn_session() as session:
        question = await session.get(Message, question_id)
        if (
            question is None
            or question.role != "user"
            or question.conversation_id != conversation_id
            or question.text.strip() != request.question.strip()
        ):
            raise HTTPException(
                422, "El mensaje actual no coincide con la conversación y la pregunta."
            )
        result = await session.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .values(message_count=func.coalesce(Conversation.message_count, 0) + 1, updated_at=now)
        )
        if cast(CursorResult[Any], result).rowcount != 1:
            raise HTTPException(404, "Conversación no encontrada.")

        answer = Message(
            role="assistant",
            conversation_id=conversation_id,
            reply_to_message_id=question_id,
            text=response.answer,
            sources=[group.model_dump() for group in response.sources],
            created_at=now,
        )
        session.add(answer)
        try:
            await session.commit()
        except IntegrityError:
            # The same turn might have finished in another worker. Roll back
            # the counter update before returning that committed result.
            await session.rollback()
            replay = await saved_answer(request, user_id)
            if replay is None:
                raise
            return replay
        response.assistant_message_id = answer.id
        return response
