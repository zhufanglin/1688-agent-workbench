"""Local draft-only bridge. No approve/generate endpoint is called here."""
import re
import httpx
from app.services.file_store import FileStore


def requested(text):
    from app.services.image_intent import is_image_query
    if is_image_query(text):return False
    if re.search(r'不要|不用|先别|取消|停止|怎么|如何',text):return False
    return bool(re.search(r'图|海报|生图|背景',text) and re.search(r'生成|制作|做|设计|画|换背景|生图',text))


def transfer(settings,session,files,brief):
    if len(brief)>3000:raise ValueError('需求超过3000字，请精简后再交给工作台。')
    if len(files)>4 or any(not f.mime_type.startswith('image/') for f in files):
        raise ValueError('本次交接支持最多4张图片；文档或文件夹解析尚未接入，请先选择商品图片。')
    references=[]
    with httpx.Client(base_url='http://127.0.0.1:8142',timeout=330,trust_env=False,follow_redirects=False) as client:
        for item in files:
            path=FileStore(settings,session).resolve(item)
            with path.open('rb') as stream:
                response=client.post('/api/files',files={'file':(item.original_name,stream,item.mime_type)})
            response.raise_for_status()
            references.append({'file_id':response.json()['id'],'role':'product','note':''})
        response=client.post('/api/handoffs',json={'brief':brief,'references':references})
        response.raise_for_status()
        result=response.json()
        ident=result['id']
        if not re.fullmatch(r'[a-f0-9]{32}',ident):raise ValueError('工作台返回的草稿编号无效。')
        return {'id':ident,'planning':result.get('planning',{})}
