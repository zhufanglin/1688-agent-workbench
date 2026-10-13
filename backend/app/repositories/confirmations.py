from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import ConfirmationStatus
from app.domain.models import ConfirmationRequest, Task


class ConfirmationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_for_update(self, confirmation_id: str) -> ConfirmationRequest | None:
        statement = (
            select(ConfirmationRequest)
            .where(ConfirmationRequest.id == confirmation_id)
            .with_for_update()
        )
        return self.session.scalar(statement)

    def get_for_user(
        self,
        confirmation_id: str,
        user_id: str,
        *,
        for_update: bool = False,
    ) -> ConfirmationRequest | None:
        statement = (
            select(ConfirmationRequest)
            .join(Task, ConfirmationRequest.task_id == Task.id)
            .where(
                ConfirmationRequest.id == confirmation_id,
                Task.user_id == user_id,
            )
        )
        if for_update:
            statement = statement.with_for_update()
        return self.session.scalar(statement)

    def list_pending_for_conversation(
        self,
        conversation_id: str,
        user_id: str,
    ) -> list[ConfirmationRequest]:
        statement = (
            select(ConfirmationRequest)
            .join(Task, ConfirmationRequest.task_id == Task.id)
            .where(
                Task.conversation_id == conversation_id,
                Task.user_id == user_id,
                ConfirmationRequest.status == ConfirmationStatus.PENDING,
            )
            .order_by(ConfirmationRequest.created_at, ConfirmationRequest.id)
        )
        return list(self.session.scalars(statement))
