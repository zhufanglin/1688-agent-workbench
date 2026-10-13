from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.domain.enums import FileStatus
from app.domain.models import AuditLog, StoredFile
from app.services.file_store import FileStore, FileStoreError


router = APIRouter()


def serialize_file(item: StoredFile) -> dict:
    return {
        "id": item.id,
        "original_name": item.original_name,
        "mime_type": item.mime_type,
        "size_bytes": item.size_bytes,
        "sha256": item.sha256,
        "status": item.status.value,
        "created_at": item.created_at,
    }


def get_file_or_404(session, file_id: str, user_id: str) -> StoredFile:
    statement = select(StoredFile).where(
        StoredFile.id == file_id,
        StoredFile.user_id == user_id,
    )
    item = session.scalar(statement)
    if item is None or item.status == FileStatus.DELETED:
        raise HTTPException(
            status_code=404,
            detail={"code": "file_not_found", "message": "File not found", "retryable": False, "details": {}},
        )
    return item


def raise_file_error(error: FileStoreError) -> None:
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": str(error), "retryable": False, "details": {}},
    ) from error


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload_file(request: Request, file: UploadFile = File(...)):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        try:
            stored = await FileStore(request.app.state.settings, session).save(file, user_id=user_id)
            session.commit()
        except FileStoreError as error:
            raise_file_error(error)
        return serialize_file(stored)


@router.get("")
def list_files(request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        statement = (
            select(StoredFile)
            .where(StoredFile.status != FileStatus.DELETED, StoredFile.user_id == user_id)
            .order_by(StoredFile.created_at.desc())
        )
        return [serialize_file(item) for item in session.scalars(statement)]


@router.get("/{file_id}")
def get_file(file_id: str, request: Request):
    with request.app.state.session_factory() as session:
        return serialize_file(get_file_or_404(session, file_id, request.state.user_id))


@router.get("/{file_id}/content")
def download_file(file_id: str, request: Request):
    with request.app.state.session_factory() as session:
        item = get_file_or_404(session, file_id, request.state.user_id)
        try:
            path = FileStore(request.app.state.settings, session).resolve(item)
        except FileStoreError as error:
            raise_file_error(error)
        return FileResponse(path, media_type=item.mime_type, filename=item.original_name)


@router.delete("/{file_id}")
def delete_file(file_id: str, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        item = get_file_or_404(session, file_id, user_id)
        item.status = FileStatus.DELETED
        session.add(AuditLog(actor_id=user_id, action="file.deleted", target_type="file", target_id=item.id, details_json={"name": item.original_name}))
        session.commit()
        return {"id": item.id, "status": "deleted"}
