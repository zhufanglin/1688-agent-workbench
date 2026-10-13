from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.enums import FileStatus
from app.domain.models import StoredFile


class FileStoreError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


MIME_TYPES = {
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".webp": {"image/webp"},
    ".csv": {"text/csv", "text/plain", "application/vnd.ms-excel"},
    ".xls": {"application/vnd.ms-excel", "application/octet-stream"},
    ".xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/zip", "application/octet-stream"},
    ".pdf": {"application/pdf"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/zip", "application/octet-stream"},
    ".zip": {"application/zip", "application/x-zip-compressed", "application/octet-stream"},
}


def signature_matches(suffix: str, header: bytes) -> bool:
    if suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if suffix == ".webp":
        return header.startswith(b"RIFF") and header[8:12] == b"WEBP"
    if suffix == ".pdf":
        return header.startswith(b"%PDF")
    if suffix in {".xlsx", ".docx", ".zip"}:
        return header.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"))
    if suffix == ".xls":
        return header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if suffix == ".csv":
        return b"\x00" not in header
    return False


class FileStore:
    def __init__(self, settings: Settings, session: Session) -> None:
        self.settings = settings
        self.session = session
        self.storage_dir = settings.storage_dir.resolve()
        self.temp_dir = self.storage_dir / "tmp"
        self.files_dir = self.storage_dir / "files"
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)

    async def save(self, upload: UploadFile, *, user_id: str) -> StoredFile:
        original_name = Path(upload.filename or "").name
        suffix = Path(original_name).suffix.lower()
        if suffix not in MIME_TYPES:
            raise FileStoreError("file_extension_unsupported", "Unsupported file extension")
        content_type = (upload.content_type or "application/octet-stream").lower()
        if content_type not in MIME_TYPES[suffix]:
            raise FileStoreError("file_mime_mismatch", "File MIME type does not match extension")

        temp_path = self.temp_dir / f"{uuid4()}.part"
        digest = sha256()
        size = 0
        header = b""
        try:
            with temp_path.open("wb") as destination:
                while chunk := await upload.read(1024 * 1024):
                    size += len(chunk)
                    if size > self.settings.max_upload_bytes:
                        raise FileStoreError("file_too_large", "File exceeds upload limit", 413)
                    if len(header) < 32:
                        header = (header + chunk)[:32]
                    digest.update(chunk)
                    destination.write(chunk)
            if size == 0:
                raise FileStoreError("file_empty", "File is empty")
            if not signature_matches(suffix, header):
                raise FileStoreError(
                    "file_signature_mismatch",
                    "File content does not match its extension",
                )

            checksum = digest.hexdigest()
            existing = self.session.scalar(
                select(StoredFile).where(
                    StoredFile.user_id == user_id,
                    StoredFile.sha256 == checksum,
                    StoredFile.status == FileStatus.READY,
                )
            )
            if existing is not None:
                temp_path.unlink(missing_ok=True)
                return existing

            file_id = str(uuid4())
            relative_name = Path("files") / checksum[:2] / f"{file_id}{suffix}"
            final_path = self.storage_dir / relative_name
            final_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path.replace(final_path)
            stored = StoredFile(
                id=file_id,
                user_id=user_id,
                original_name=original_name,
                stored_name=relative_name.as_posix(),
                mime_type=content_type,
                size_bytes=size,
                sha256=checksum,
                status=FileStatus.READY,
            )
            self.session.add(stored)
            self.session.flush()
            return stored
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
        finally:
            await upload.close()

    def resolve(self, stored: StoredFile) -> Path:
        path = (self.storage_dir / stored.stored_name).resolve()
        if not path.is_relative_to(self.storage_dir) or not path.is_file():
            raise FileStoreError("file_content_missing", "Stored file content is missing", 404)
        return path

    def save_generated(
        self,
        data: bytes,
        *,
        user_id: str,
        original_name: str,
        suffix: str = ".png",
        mime_type: str = "image/png",
    ) -> StoredFile:
        suffix = suffix.lower()
        if suffix not in MIME_TYPES or not signature_matches(suffix, data[:32]):
            raise FileStoreError("generated_file_invalid", "Generated image bytes are invalid")
        checksum = sha256(data).hexdigest()
        existing = self.session.scalar(
            select(StoredFile).where(
                StoredFile.user_id == user_id,
                StoredFile.sha256 == checksum,
                StoredFile.status == FileStatus.READY,
            )
        )
        if existing is not None:
            return existing
        file_id = str(uuid4())
        relative_name = Path("files") / checksum[:2] / f"{file_id}{suffix}"
        final_path = self.storage_dir / relative_name
        final_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.temp_dir / f"{uuid4()}.part"
        try:
            temp_path.write_bytes(data)
            temp_path.replace(final_path)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
        stored = StoredFile(
            id=file_id,
            user_id=user_id,
            original_name=Path(original_name).name,
            stored_name=relative_name.as_posix(),
            mime_type=mime_type,
            size_bytes=len(data),
            sha256=checksum,
            status=FileStatus.READY,
        )
        self.session.add(stored)
        self.session.flush()
        return stored
