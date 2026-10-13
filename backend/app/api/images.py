from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import select

from app.domain.models import ImageCall
from app.domain.models import Task
from app.repositories.tasks import TaskRepository
from app.services.image_service import ImageGenerateRequest, ImageService


router = APIRouter()


def serialize_image(item: ImageCall) -> dict:
    return {
        "image_call_id": item.id,
        "task_id": item.task_id,
        "file_id": item.output_file_id,
        "file_url": f"/api/files/{item.output_file_id}/content" if item.output_file_id else None,
        "slot_key": item.slot_key,
        "version": item.version,
        "model": item.model,
        "prompt": item.prompt,
        "size": item.size,
        "quality": item.quality,
        "reference_file_ids": item.reference_file_ids_json,
        "usage": item.usage_json,
        "accepted": item.accepted,
        "review_status": item.review_status,
        "status": item.status.value,
        "created_at": item.created_at,
    }


def image_service(request: Request, session) -> ImageService:
    if request.app.state.image_client is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "ark_key_missing", "message": "ARK_API_KEY is not configured", "retryable": False, "details": {}},
        )
    return ImageService(request.app.state.image_client, request.app.state.settings, session)


def get_image_for_user(session, image_call_id: str, user_id: str) -> ImageCall | None:
    statement = (
        select(ImageCall)
        .join(Task, ImageCall.task_id == Task.id)
        .where(ImageCall.id == image_call_id, Task.user_id == user_id)
    )
    return session.scalar(statement)


@router.post("/generate", status_code=status.HTTP_201_CREATED)
def generate_image(payload: ImageGenerateRequest, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        try:
            if TaskRepository(session).get_for_user(payload.task_id, user_id) is None:
                raise LookupError(f"task {payload.task_id} was not found")
            result = image_service(request, session).generate(payload, actor_id=user_id)
            session.commit()
        except HTTPException:
            raise
        except LookupError as error:
            raise HTTPException(
                status_code=404,
                detail={"code": "image_not_found", "message": str(error), "retryable": False, "details": {}},
            ) from error
        except Exception as error:
            raise HTTPException(
                status_code=422,
                detail={"code": "image_generation_failed", "message": str(error), "retryable": False, "details": {}},
            ) from error
        data = result.model_dump(mode="json")
        data["file_url"] = f"/api/files/{result.file_id}/content"
        return data


@router.get("")
def list_images(
    request: Request,
    task_id: str = Query(min_length=1),
    slot_key: str | None = None,
):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        statement = (
            select(ImageCall)
            .join(Task, ImageCall.task_id == Task.id)
            .where(ImageCall.task_id == task_id, Task.user_id == user_id)
        )
        if slot_key:
            statement = statement.where(ImageCall.slot_key == slot_key)
        statement = statement.order_by(ImageCall.slot_key, ImageCall.version.desc())
        return [serialize_image(item) for item in session.scalars(statement)]


@router.post("/{image_call_id}/accept")
def accept_image(image_call_id: str, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        try:
            if get_image_for_user(session, image_call_id, user_id) is None:
                raise LookupError(f"image call {image_call_id} was not found")
            item = image_service(request, session).accept(image_call_id, actor_id=user_id)
            session.commit()
        except LookupError as error:
            raise HTTPException(status_code=404, detail={"code": "image_not_found", "message": str(error), "retryable": False, "details": {}}) from error
        return serialize_image(item)


@router.post("/{image_call_id}/reject")
def reject_image(image_call_id: str, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        try:
            if get_image_for_user(session, image_call_id, user_id) is None:
                raise LookupError(f"image call {image_call_id} was not found")
            item = image_service(request, session).reject(image_call_id, actor_id=user_id)
            session.commit()
        except LookupError as error:
            raise HTTPException(status_code=404, detail={"code": "image_not_found", "message": str(error), "retryable": False, "details": {}}) from error
        return serialize_image(item)
