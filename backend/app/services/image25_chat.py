"""Chat adapter for the existing image2.5 engine; preparation never calls a model."""
import re
from fastapi import HTTPException
from app.domain.models import StoredFile
from app.domain.enums import FileStatus


def requested(text):
    from app.services.image_intent import is_image_query
    if is_image_query(text):
        return False
    if re.search(r'(?:不要|不用|先别|取消|停止)(?:再|帮我)?(?:生成|生图|制作|做图)', text):
        return False
    if re.match(r'^(?:怎么|如何|能不能|可以吗)', text.strip()):
        return False
    return bool(re.search(r'生成|生图|做|制作|设计|画|来一|换背景|换个背景', text) and
                re.search(r'图|海报|背景|试穿|佩戴|image', text, re.I))


def route(request, session, repository, conversation_id, user_message, content, files):
    if not request.app.state.settings.ecommerce_generation_enabled or not requested(content):
        return None
    if re.search(r'分屏|全套|整套|套图|[二三四五六七八九十两]+张', content) or any(int(n)>1 for n in re.findall(r'(\d+)\s*张',content)):
        return {'type':'chat','text':'image2.5 对话生图现在按单张执行。可以先说“生成一张商品图”，多张需求暂不自动拆分。'}
    images=[f for f in files if f.mime_type.startswith('image/')]
    if not images and not re.search(r'纯文|不要参考|不用参考|不参考|概念图',content):
        for message in reversed(repository.list_messages(conversation_id)):
            if message.id == user_message.id: continue
            ids=[a.get('id') for a in (message.content_json or {}).get('attachments',[]) if a.get('mime_type','').startswith('image/')]
            if ids:
                images=[f for ident in ids if (f:=session.get(StoredFile,ident)) and f.user_id==request.state.user_id and f.status==FileStatus.READY]
                break
    if len(images)>1:
        return {'type':'chat','text':'这次先使用一张商品原图。请单独上传要制作的那张图，再说你的要求；商品名称和卖点可以选填。'}
    if len(content)>2900:
        return {'type':'chat','text':'这次要求较长，请压缩到约 2900 字以内再生成，避免遗漏要求。'}
    image_type='detail' if re.search(r'详情|长图',content) else 'main'
    from app.services.ecommerce_generation.model_options import sizes as model_sizes
    model_id=(user_message.content_json or {}).get('image_model_id','configured-default')
    size='1440x3120' if image_type=='detail' else '1024x1024'
    explicit_sizes=re.findall(r'(\d{3,5})\s*[xX×*]\s*(\d{3,5})',content)
    if model_id!='configured-default' and explicit_sizes:
        size='x'.join(explicit_sizes[0])
    if size not in model_sizes(model_id,image_type):
        return {'type':'chat','text':'所选生图模型不支持这个尺寸，请选择 '+ '、'.join(model_sizes(model_id,image_type))+' 后重新提交。没有替你切换模型或尺寸。'}
    sizes=(getattr(user_message,'content_json',{}) or {}).get('image_sizes') or {}
    provided=list((sizes.get('slots') or {}).values())+[v for k,v in sizes.items() if k in ('main_images','detail_images') and v]
    if any(f'{w}x{h}'!=size for w,h in explicit_sizes) or any(str(v)!=size for v in provided):
        return {'type':'chat','text':f'当前这条 image2.5 链路支持本用途的 {size} 尺寸。请确认按这个尺寸生成，或调整需求；没有替你改尺寸。'}
    from app.api.ecommerce_jobs import create_job
    from app.services.ecommerce_generation.contracts import JobRequest
    session.commit()
    payload=JobRequest(request_id='chat-image25:'+user_message.id,conversation_id=conversation_id,
        generation_mode='reference' if images else 'text',reference_file_id=images[0].id if images else None,
        brief=content,image_type=image_type,size=size,max_iterations=3,model_id=model_id)
    try:
        job=create_job(payload,request)
    except HTTPException as error:
        if error.status_code not in (422,503): raise
        return {'type':'chat','text':'image2.5 生图服务或参考图暂不可用，请检查服务配置或重新上传图片后再试。未切换到其他生图模型。'}
    hint='可以补充商品名称、卖点或风格，但不必填写表单。'
    if not images: hint+='这次没有商品原图，将生成概念图。'
    return {'type':'image25_job','ecommerce_job_id':job['id'],
        'text':f'已按你的描述准备一张图片，尺寸 {size}。'+hint+'确认后生成初稿、检查文字与商品外观，必要时最多修正三轮，再保留更好的版本。'}
