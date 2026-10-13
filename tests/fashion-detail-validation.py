"""User-authorized single-call Seedream validation. Durable id prevents paid replay."""
import json,time,hashlib,shutil
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid5,NAMESPACE_URL
from fastapi import BackgroundTasks
from app.config import Settings
from app.main import create_app
from app.domain.models import Task,ImageCall,StoredFile,ConfirmationRequest
from app.domain.enums import TaskStatus
from app.domain.agent_schemas import AgentState,AgentStepState
from app.repositories.tasks import TaskRepository
from app.services.file_store import FileStore
from app.services.confirmation_gate import ConfirmationGate
from app.api.templates import orchestrator,run_job,execute_job
from sqlalchemy import select
from PIL import Image

root=Path(__file__).resolve().parents[1]
out=root/'verification/detail-pages'
settings=Settings();app=create_app(settings)
request=SimpleNamespace(app=app,state=SimpleNamespace(user_id='pilot'))
id=str(uuid5(NAMESPACE_URL,'fashion-detail-validation-20260910-v1'))
prompt=(out/'fashion-prompt-v1.txt').read_text(encoding='utf-8')
source=None
style=Path('C:/Users/30290/Desktop/短视频部署/测试/微信图片_20260902233905_95_229.png')
with app.state.session_factory() as session:
    existing=session.get(Task,id)
    if existing and (existing.error_json or {}).get('code') != 'invalid_agent_state':
        print(json.dumps({'task_id':id,'status':existing.status.value,'note':'existing validation; no automatic replay'}));raise SystemExit(0)
    store=FileStore(settings,session)
    reference=store.save_generated(style.read_bytes(),user_id='pilot',original_name='女装模特参考.png',suffix='.png',mime_type='image/png')
    source=reference.id
    task=existing or TaskRepository(session).create('pilot','女装完整长图 · 白衬衫',skill_name='template_image_workflow',task_id=id)
    task.status=TaskStatus.QUEUED;task.error_json=None
    state=AgentState(goal=task.title,scenario='general',workflow_key='template_image_workflow',steps=[AgentStepState(step_key='generate-template-image',skill_name='product_image_generate',status='queued',idempotency_key=f'{id}:generate-template-image:v1')],entities={'slot_key':'detail-1','prompt':prompt,'size':'1440x3120','quality':'high','reference_file_ids':[source]})
    task.input_json={'agent_state':state.model_dump(mode='json'),'template':{'id':'direct-long-validation','product_name':'白衬衫','selling_points':'包装可见事实','reference_file_id':source,'size':'1440x3120','workflow':'xinghe-detail-direct','provenance':{'name':'xinghe-ecommerce-detail','version':'4.0/user-single-long-override','adapter_version':'fashion-validation-v1','content_sha256':hashlib.sha256(prompt.encode()).hexdigest()}}}
    from app.services.text_quality import TextContract
    copy=[('title','白衬衫',[.07,.08,.48,.17]),('intro','简约通勤新意',[.07,.19,.49,.25]),('details','清晰的翻领',[.53,.32,.94,.38]),('details-copy','自然呈现领口线条',[.53,.40,.94,.45]),('close','细节近赏',[.07,.49,.46,.54]),('close-copy','翻领与同色纽扣',[.07,.56,.46,.61]),('scene','日常穿搭灵感',[.07,.68,.49,.74]),('summary','简约，自有风格',[.50,.85,.94,.92])]
    contract=TextContract.model_validate({'regions':[{'id':k,'text':t,'box':b} for k,t,b in copy]})
    state.entities['prompt']=prompt+'\n预留文案区域（不要绘制文字）：'+contract.model_dump_json()
    task.input_json={**task.input_json,'text_contract':contract.model_dump(mode='json'),'agent_state':state.model_dump(mode='json')}
    session.commit()
    orchestrator(app,session,prepare_only=True).resume(id,'pilot')
    approval=session.scalar(select(ConfirmationRequest).where(ConfirmationRequest.task_id==id))
    ConfirmationGate(session).approve(approval.id,version=approval.version,actor_id='pilot',idempotency_key=f'direct-validation:{id}')
    session.commit()
print(json.dumps({'task_id':id,'status':'dispatching','requested_images':1,'reference_images':1,'size':'1440x3120'}),flush=True)
started=time.monotonic()
run_job(id,request,BackgroundTasks());execute_job(app,id,'pilot')
with app.state.session_factory() as session:
    task=session.get(Task,id)
    calls=list(session.scalars(select(ImageCall).where(ImageCall.task_id==id)))
    report={'task_id':id,'status':task.status.value,'elapsed_seconds':round(time.monotonic()-started,2),'model':settings.image_model,'requested_size':'1440x3120','reference_images':1,'recorded_image_calls':len(calls),'actual_cost_cny':None,'cost_note':'接口未返回实际结算费用；以服务商账单为准','outputs':[]}
    for call in calls:
        (out/'fashion-effective-prompt-v1.txt').write_text(call.prompt,encoding='utf-8')
        file=session.get(StoredFile,call.output_file_id)
        if file:
            path=FileStore(settings,session).resolve(file);dest=out/('fashion-long-v1'+path.suffix);shutil.copy2(path,dest)
            quality=(call.usage_json or {}).get('text_quality',{})
            if quality.get('corrected_file_id'):
                corrected=session.get(StoredFile,quality['corrected_file_id'])
                shutil.copy2(FileStore(settings,session).resolve(corrected),out/'fashion-finished-v1.png')
            with Image.open(dest) as image:dimensions=list(image.size)
            report['outputs'].append({'path':str(dest),'dimensions':dimensions,'latency_ms':call.latency_ms,'usage':call.usage_json})
    (out/'fashion-validation-v1.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,default=str),flush=True)
