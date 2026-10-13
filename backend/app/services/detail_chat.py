"""Deterministic explicit-intent routing; no extra model or fee before consent."""
import re
from app.domain.models import StoredFile, Task
from app.domain.enums import FileStatus


def wants_detail(text):
    from app.services.image_intent import is_image_query
    if is_image_query(text): return False
    if re.search(r'不要|不用|不做|先别|怎么|如何',text):return False
    return bool(re.search(r'做|制作|生成|设计|来一',text) and
                (re.search(r'详情(?:页|长图|图)|电商长图|商品长图',text) or
                 (re.search(r'京东|淘宝|天猫',text) and re.search(r'商品图|电商.*图',text))))


def wants_product_asset_workflow(text):
    """Yield whole product-asset planning to the main Agent orchestrator."""
    assets=bool(re.search(r'素材|套图|图组',text))
    planning=bool(re.search(r'规划|策划|素材(?:计划|方案)',text))
    whole_set=bool(re.search(r'全套|整套|套图|图组|成套|(?:[2-9]|[1-9]\d+)\s*张|[二三四五六七八九十百两]+\s*张',text))
    creation=bool(re.search(r'做|制作|生成|设计',text))
    visual=bool(re.search(r'主图|商品图|详情图|素材|海报|套图|图组',text))
    explicit_price=bool(re.search(r'价格|产品价格|价格信息|单价|price',text,re.I))
    return (assets and (planning or (whole_set and creation))) or (
        creation and visual and explicit_price
    )


def is_multi_image_request(text):
    return bool(re.search(r'全套|整套|套图|多角度|[二三四五六七八九十]+\s*张',text)
                or any(int(n)>1 for n in re.findall(r'(\d+)\s*张',text)))


def route(request,session,repository,conversation_id,user_message,content,files):
    history=repository.list_messages(conversation_id)
    assistants=[m for m in history if m.role.value=='assistant']
    previous=assistants[-1].content_json if assistants else {}
    message_data=getattr(user_message,'content_json',{}) or {}
    selected_sizes=message_data.get('image_sizes') or previous.get('visual_image_sizes')
    incoming=[f for f in files if f.mime_type.startswith('image/')]
    if (previous.get('detail_image_request') or previous.get('template_selection_request') or previous.get('reference_role_request') or previous.get('visual_information_request')) and re.search(r'不用做|不要做|取消|先别做|不做了',content):
        return {'type':'chat','text':'已取消这次商品图准备，没有调用生图模型。'}
    if re.search(r'不要|不用|不做|先别|怎么|如何|有哪些',content):return None
    if '分屏' in content:
        return {'type':'chat','text':'独立的分屏详情长图模块已移除，不再创建或执行合成长图任务。已有文件保留在素材库；单张商品图仍可在 Agent 对话中制作。'}
    from app.services.template_selection import select_template,selection_message
    selected=select_template(content)
    pending=previous.get('template_selection_request') or previous.get('reference_role_request') or previous.get('visual_information_request') or previous.get('detail_image_request')
    explicit=bool(re.search(r'模板\s*[:：]',content))
    matched_request=bool(re.search(r'做|制作|生成|设计|创建|来一|换背景',content) and selected)
    if '分屏' not in content and selected is not None and is_multi_image_request(content) and (explicit or matched_request or pending):
        return {'type':'chat','text':'当前这些入口只接通单张预览，完整套图流程尚未接通。我没有将你的多张要求改成单张任务。可以先明确要求一张预览，或保留整套需求等待接入。'}
    if wants_product_asset_workflow(content) and not explicit:return None
    visual_request=bool(re.search(r'做|制作|生成|设计|创建|来一|换背景',content) and re.search(r'主图|商品图(?:片)?|模特图|场景图|二创|A\+|换背景',content,re.I))
    # Pending visual questions do not turn greetings/discussion into new tasks.
    continuation=bool(incoming or selected or re.search(r'(?:商品名称|品名|产品名称|卖点|特点|参数|规格|商品图|风格图|模特图)\s*[:：]',content))
    if pending and not (continuation or explicit or matched_request or visual_request or wants_detail(content)):
        return None
    if not wants_detail(content) and not explicit and not matched_request and not visual_request and not pending and not (incoming and previous.get('detail_image_request')):return None
    if pending:
        content=previous.get('detail_request','')+'\n'+content
        if '分屏' in content:
            return {'type':'chat','text':'此前的分屏详情长图模块已移除，旧准备流程不再继续。已有文件保留在素材库。'}
    selected=select_template(content)
    if '分屏' not in content and selected is None:
        from app.services.chat_visual_options import selection_reply
        return {**selection_reply(content),'visual_image_sizes':selected_sizes}
    if '分屏' not in content and is_multi_image_request(content):
        return {'type':'chat','text':'当前这些入口只接通单张预览，完整套图流程尚未接通。我没有将你的多张要求改成单张任务。可以先明确要求一张预览，或保留整套需求等待接入。'}
    images=incoming
    if pending and previous.get('reference_image_ids'):
        saved=[session.get(StoredFile,id) for id in previous.get('reference_image_ids',[])]
        saved=[f for f in saved if f and f.user_id==request.state.user_id and f.status==FileStatus.READY]
        images=saved+[f for f in incoming if f.id not in {s.id for s in saved}]
    if not images:
        # Only references that this conversation actually used; never silently pick
        # another product from the global account's most recent upload.
        for message in reversed(history):
            ids=[a.get('id') for a in (message.content_json or {}).get('attachments',[]) if a.get('mime_type','').startswith('image/')]
            if ids:
                images=[f for id in ids if (f:=session.get(StoredFile,id)) and f.user_id==request.state.user_id and f.status==FileStatus.READY]
                if images:break
    if not images:
        return {'type':'chat','text':'请上传这件商品的清晰原图，并填写“商品名称：…”。我会保留当前用途，补齐后展示 Skill、尺寸和人工确认卡；现在不会生成。','detail_image_request':True,'detail_request':content,'visual_image_sizes':selected_sizes}
    roles={'product':images[0].id}
    if '分屏' not in content:
        from app.services.reference_roles import assign_roles
        try:
            roles=assign_roles(content,images,selected.get('required_roles',[]))
            if 'model' in roles and 'model' not in selected.get('optional_roles',[]):raise ValueError('此模板不支持模特参考图，请改选模特模板')
        except ValueError as error:
            listing='；'.join(f'{i}：{f.original_name}' for i,f in enumerate(images,1))
            return {'type':'chat','text':str(error)+'。图片顺序：'+listing+'。请按实际用途回复，例如“商品图：1，风格图：2”或“商品图：1，模特图：2”；缺图请先上传。',
                'reference_role_request':True,'reference_image_ids':[f.id for f in images],'detail_request':content,'visual_image_sizes':selected_sizes}
    photo=next(f for f in images if f.id==roles['product'])
    matches=[value.strip() for value in re.findall(r'(?:商品名称|品名|产品名称)[^\S\r\n]*[:：][^\S\r\n]*([^\r\n，。；]{1,32})',content) if value.strip()]
    name=matches[-1].strip() if matches else '商品展示'
    if not matches and '分屏' not in content:
        return {'type':'chat','text':'已保留商品原图和本次用途。请填写：商品名称：…。无需补充与这张图片无关的价格或库存。',
                'visual_information_request':True,'visual_missing_fields':['商品名称'],'detail_request':content,
                'reference_image_ids':[f.id for f in images],
                'visual_image_sizes':selected_sizes}
    points_match=re.findall(r'(?:卖点|特点)\s*[:：]\s*([^\n]{1,100})',content)
    points=points_match[-1].strip() if points_match else '看见商品原貌\n呈现包装与细节'
    params_match=re.findall(r'(?:参数|规格)\s*[:：]\s*([^\n]{1,100})',content)
    parameters=params_match[-1].strip() if params_match else ''
    if '分屏' not in content:
        from app.api.templates import TemplateJobInput,prepare_template_job
        sizes=selected_sizes or {}
        group='detail' if selected['category']=='detail' else 'main'
        size=sizes.get('slots',{}).get(group+'-1') or sizes.get(group+'_images')
        session.commit()
        job=prepare_template_job(TemplateJobInput(template_id=selected['id'],product_name=name,
            selling_points=points+('\n'+parameters if parameters else ''),reference_file_id=photo.id,
            style_file_id=roles.get('style'),model_file_id=roles.get('model'),
            creative_brief=content[:4000],size=size,request_id=f'chat-native:{user_message.id}'),request)
        with request.app.state.session_factory() as separate:
            task=separate.get(Task,job['id']);task.conversation_id=conversation_id;separate.commit()
        return {'type':'native_detail','native_job_id':job['id'],'text':f"已选择「{selected['name']}」，使用 {job['provenance']['name']} 的设计规则，尺寸 {job['size']}。确认后生成一张预览；模板效果仍待实测。"}
