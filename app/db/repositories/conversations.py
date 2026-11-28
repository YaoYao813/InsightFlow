"""Conversation/message persistence for the chat endpoint."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.schemas import BaseSchema
from app.db.models import Conversation, Message

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class ConversationRef(BaseSchema):
    id: uuid.UUID
    title: str | None = None


class ConversationRepository:
    """Small repository; user isolation is enforced on every lookup."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def get_or_create(
        self,
        *,
        user_id: uuid.UUID,
        conversation_id: str | None,
        data_source_id: uuid.UUID,
        title: str,
    ) -> ConversationRef:
        async with self._session_factory() as session:
            if conversation_id:
                try:
                    parsed = uuid.UUID(conversation_id)
                except ValueError as exc:
                    raise NotFoundError("conversation not found") from exc
                row = await session.get(Conversation, parsed)
                if row is None or row.user_id != user_id or row.status != "active":
                    raise NotFoundError("conversation not found")
                return ConversationRef(id=row.id, title=row.title)
            row = Conversation(
                user_id=user_id,
                title=title[:80],
                data_source_id=data_source_id,
                status="active",
                last_message_at=datetime.now(UTC),
            )
            session.add(row)
            await session.commit()
            return ConversationRef(id=row.id, title=row.title)

    async def add_message(
        self,
        conversation_id: uuid.UUID,
        *,
        role: str,
        content: str,
        tokens: int | None = None,
    ) -> uuid.UUID:
        async with self._session_factory() as session:
            message = Message(
                conversation_id=conversation_id,
                role=role,
                content=content,
                tokens=tokens,
            )
            session.add(message)
            conversation = await session.get(Conversation, conversation_id)
            if conversation is not None:
                conversation.last_message_at = datetime.now(UTC)
            await session.commit()
            return message.id

    async def list_messages(
        self,
        conversation_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        limit: int = 100,
    ) -> list[Message]:
        async with self._session_factory() as session:
            conversation = await session.get(Conversation, conversation_id)
            if conversation is None or conversation.user_id != user_id:
                raise NotFoundError("conversation not found")
            from sqlalchemy import select

            result = await session.execute(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at)
                .limit(limit)
            )
            return list(result.scalars())

    async def recent_messages(
        self,
        conversation_id: uuid.UUID,
        *,
        limit: int = 6,
    ) -> list[Message]:
        """L1 memory: latest turns in chronological order."""
        from sqlalchemy import select

        async with self._session_factory() as session:
            result = await session.execute(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at.desc())
                .limit(limit)
            )
            return list(reversed(list(result.scalars())))
