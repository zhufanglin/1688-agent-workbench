"""Explicit, read-only workbench commands. Never execute model-produced code/URLs."""
import re
from sqlalchemy import select
from app.domain.models import Task, StoredFile
from app.domain.enums import FileStatus

PAGES = {
    '任务中心': '/dashboard', '任务看板': '/dashboard',
    '电商工作台': '/creative-studio', '电商创作台': '/creative-studio', '创作台': '/creative-studio',
    '素材库': '/files', '资料库': '/files', '商品与上架': '/listing',
    '上架准备': '/listing', 'Agent协作': '/agent', 'Agent对话': '/agent',
    '人工确认': '/confirmations', '设置': '/usage', '用量': '/usage',
    '选品采购': '/sourcing', '制造业工作台': '/manufacturing',
}


def execute_read_command(session, user_id, content, page_path=None):
    text = content.strip().rstrip('。！!')
    from app.services.image_intent import is_image_query
    if is_image_query(text):
        studio = bool(re.search(r'创作台|电商工作台', text))
        return {'text': '这是查看已有图片的请求，不会新建生图任务。' + (
            '正在打开电商创作台，请在其中查看生成记录；助手目前尚未接入该独立创作台的历史查询接口。' if studio else
            '正在打开素材库查看已保存图片；这里只显示已有素材，不代表所有任务都已完成。'),
            'action': {'type': 'navigate', 'path': '/creative-studio' if studio else '/files'}}
    match = re.fullmatch(r'(?:请|麻烦)?(?:帮我|带我)?(?:打开|跳转到|跳转|进入|前往|切换到|去)(.+?)(?:页面)?', text)
    if match and match[1].strip() in PAGES:
        name = match[1].strip()
        return {'text': f'正在打开{name}。', 'action': {'type': 'navigate', 'path': PAGES[name]}}
    if text in {'我在哪个页面', '当前是什么页面', '当前页面是什么'}:
        name = next((name for name, path in PAGES.items() if path == page_path), None)
        return {'text': f'当前页面：{name}。' if name else '暂未取得当前页面位置。'}
    if text in {'查看我的任务', '查询任务', '查看任务进度', '列出我的任务'}:
        rows = session.scalars(select(Task).where(Task.user_id == user_id).order_by(Task.created_at.desc()).limit(20)).all()
        return {'text': '最近任务（最多 20 条）：\n' + '\n'.join(f'• {row.title}：{row.status.value}' for row in rows) if rows else '当前账号暂无任务。'}
    if text in {'查看我的文件', '查询素材', '列出我的文件', '查看素材列表'}:
        rows = session.scalars(select(StoredFile).where(StoredFile.user_id == user_id, StoredFile.status != FileStatus.DELETED).order_by(StoredFile.created_at.desc()).limit(20)).all()
        return {'text': '最近文件（含上传资料，最多 20 条）：\n' + '\n'.join(f'• {row.original_name}' for row in rows) if rows else '当前账号暂无文件。'}
    return None
