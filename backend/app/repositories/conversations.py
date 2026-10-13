from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import MessageRole, ModelMode
from app.domain.models import Conversation, Message, utc_now


class ConversationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        user_id: str,
        title: str,
        model_mode: ModelMode,
    ) -> Conversation:
        conversation = Conversation(
            user_id=user_id,
            title=title,
            active_model_mode=model_mode,
        )
        self.session.add(conversation)
        self.session.flush()
        return conversation

    def append_message(
        self,
        conversation_id: str,
        role: MessageRole,
        content: dict,
        model_call_id: str | None = None,
    ) -> Message:
        # SQLite's datetime representation can collapse two immediate inserts to
        # the same timestamp.  Message IDs are random UUIDs, so they cannot be a
        # chronological tiebreaker for a user turn followed by an assistant turn.
        # Keep message order monotonic within this request/session.
        created_at = utc_now()
        previous_created_at = self.session.info.get("last_conversation_message_at")
        if previous_created_at is not None and created_at <= previous_created_at:
            created_at = previous_created_at + timedelta(microseconds=1)
        self.session.info["last_conversation_message_at"] = created_at
        message = Message(
            conversation_id=conversation_id,
            role=role,
            content_json=content,
            model_call_id=model_call_id,
            created_at=created_at,
        )
        self.session.add(message)
        conversation = self.session.get(Conversation, conversation_id)
        if conversation is not None:
            conversation.updated_at = utc_now()
        self.session.flush()
        return message

    def get_for_user(self, conversation_id: str, user_id: str) -> Conversation | None:
        statement = select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
        return self.session.scalar(statement)

    def list_messages(self, conversation_id: str) -> list[Message]:
        statement = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, Message.id)
        )
        return list(self.session.scalars(statement))
