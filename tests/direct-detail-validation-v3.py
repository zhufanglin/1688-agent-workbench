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
id=str(uuid5(NAMESPACE_URL,'direct-detail-validation-20260910-text-v3'))
prompt=(out/'direct-prompt-v3.txt').read_text(encoding='utf-8')
source='3f57bbf4-269f-4559-9d02-c43faeb6cdc3'
style=out/'direct-long-v2.jpg'
with app.state.session_factory() as session:
    existing=session.get(Task,id)
    if existing and (existing.error_json or {}).get('code') != 'invalid_agent_state':
        print(json.dumps({'task_id':id,'status':existing.status.value,'note':'existing validation; no automatic replay'}));raise SystemExit(0)
    store=FileStore(settings,session)
    reference=store.save_generated(style.read_bytes(),user_id='pilot',original_name='已认可的长图参考.jpg',suffix='.jpg',mime_type='image/jpeg')
    task=existing or TaskRepository(session).create('pilot','完整长图直接生成验证 · 东方树叶',skill_name='template_image_workflow',task_id=id)
    task.status=TaskStatus.QUEUED;task.error_json=None
    state=AgentState(goal=task.title,scenario='general',workflow_key='template_image_workflow',steps=[AgentStepState(step_key='generate-template-image',skill_name='product_image_generate',status='queued',idempotency_key=f'{id}:generate-template-image:v1')],entities={'slot_key':'detail-1','prompt':prompt,'size':'1440x3120','quality':'high','reference_file_ids':[source,reference.id]})
    task.input_json={'agent_state':state.model_dump(mode='json'),'template':{'id':'direct-long-validation','product_name':'东方树叶黑乌龙','selling_points':'包装可见事实','reference_file_id':source,'size':'1440x3120','workflow':'xinghe-detail-direct','provenance':{'name':'xinghe-ecommerce-detail','version':'4.0/user-single-long-override','adapter_version':'direct-validation-v3','content_sha256':hashlib.sha256(prompt.encode()).hexdigest()}}}
    session.commit()
    orchestrator(app,session,prepare_only=True).resume(id,'pilot')
    approval=session.scalar(select(ConfirmationRequest).where(ConfirmationRequest.task_id==id))
    ConfirmationGate(session).approve(approval.id,version=approval.version,actor_id='pilot',idempotency_key=f'direct-validation:{id}')
    session.commit()
print(json.dumps({'task_id':id,'status':'dispatching','requested_images':1,'reference_images':2,'size':'1440x3120'}),flush=True)
started=time.monotonic()
run_job(id,request,BackgroundTasks());execute_job(app,id,'pilot')
with app.state.session_factory() as session:
    task=session.get(Task,id)
    calls=list(session.scalars(select(ImageCall).where(ImageCall.task_id==id)))
    report={'task_id':id,'status':task.status.value,'elapsed_seconds':round(time.monotonic()-started,2),'model':settings.image_model,'requested_size':'1440x3120','reference_images':2,'recorded_image_calls':len(calls),'actual_cost_cny':None,'cost_note':'接口未返回实际结算费用；以服务商账单为准','outputs':[]}
    for call in calls:
        (out/'direct-effective-prompt-v3.txt').write_text(call.prompt,encoding='utf-8')
        file=session.get(StoredFile,call.output_file_id)
        if file:
            path=FileStore(settings,session).resolve(file);dest=out/('direct-long-v3'+path.suffix);shutil.copy2(path,dest)
            with Image.open(dest) as image:dimensions=list(image.size)
            report['outputs'].append({'path':str(dest),'dimensions':dimensions,'latency_ms':call.latency_ms,'usage':call.usage_json})
    (out/'direct-validation-v3.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,default=str),flush=True)
