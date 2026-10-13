"""Archive explicit export requests without re-running business work."""
import hashlib
import json

from sqlalchemy import select

from app.domain.enums import FileStatus
from app.domain.models import AuditLog, StoredFile
from app.services.file_store import FileStore, FileStoreError


def archive_export(session, settings, task, *, content, summary, source, fmt, filename, mime_type):
    fmt = 'md' if fmt == 'markdown' else fmt
    snapshot = json.dumps({'task_id': task.id, 'format': fmt, 'title': task.title,
                           'output': task.output_json, 'summary': summary, 'source': source},
                          ensure_ascii=False, sort_keys=True, default=str)
    fingerprint = hashlib.sha256(snapshot.encode('utf-8')).hexdigest()
    store = FileStore(settings, session)
    logs = session.scalars(select(AuditLog).where(AuditLog.actor_id == task.user_id, AuditLog.action == 'file.task_exported'))
    for log in logs:
        if (log.details_json or {}).get('fingerprint') != fingerprint:
            continue
        stored = session.get(StoredFile, log.target_id)
        if stored is not None and stored.user_id == task.user_id and stored.status == FileStatus.READY:
            try:
                return store.resolve(stored).read_bytes()
            except FileStoreError:
                pass
    data = content.encode('utf-8')
    stored = store.save_export(data, user_id=task.user_id, original_name=filename,
                               suffix=f'.{fmt}', mime_type=mime_type.split(';')[0])
    session.add(AuditLog(actor_id=task.user_id, action='file.task_exported', target_type='file', target_id=stored.id,
                        details_json={'task_id': task.id, 'conversation_id': task.conversation_id,
                                      'format': fmt, 'fingerprint': fingerprint}))
    session.flush()
    return data
