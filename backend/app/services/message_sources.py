from fastapi import HTTPException
from sqlalchemy import select

from app.domain.enums import FileStatus, TaskStatus
from app.domain.models import StoredFile, Task

PRODUCT_WORKFLOWS = ('product_data_workflow', 'product_asset_workflow')


def resolve_message_sources(session, *, user_id, conversation_id, content, file_ids, source_task_id=None):
    files = []
    for file_id in dict.fromkeys(file_ids):
        item = session.get(StoredFile, file_id)
        if item is None or item.user_id != user_id or item.status != FileStatus.READY:
            raise HTTPException(422, detail={'code': 'attachment_unavailable', 'message': '附件不可用或已删除，请移除后重新上传。', 'details': {}})
        files.append(item)
    candidates = list(session.scalars(select(Task).where(
        Task.user_id == user_id, Task.conversation_id == conversation_id,
        Task.status == TaskStatus.COMPLETED, Task.skill_name.in_(PRODUCT_WORKFLOWS),
    ).order_by(Task.created_at.desc())))
    if source_task_id:
        if not any(item.id == source_task_id for item in candidates):
            raise HTTPException(422, detail={'code': 'source_unavailable', 'message': '所选商品任务不属于当前会话或尚未完成。', 'details': {}})
    elif any(word in content for word in ('刚才', '上述', '上面的', '这款', '这个', '继续', '它')) and not any(word in content for word in ('另一款', '换个商品', '换一款')):
        if len(candidates) > 1:
            raise HTTPException(409, detail={
                'code': 'product_source_required',
                'message': '这段会话有多份商品资料，请选择本次使用哪一份。',
                'details': {'candidates': [{'id': item.id, 'title': item.title, 'created_at': str(item.created_at)} for item in candidates]},
            })
        if candidates:
            source_task_id = candidates[0].id
    return files, source_task_id
