"""User-requested single preview through the real catalog prepare/run pipeline."""
import json,time,shutil
from pathlib import Path
from types import SimpleNamespace
from fastapi import BackgroundTasks
from sqlalchemy import select
from app.config import Settings
from app.main import create_app
from app.services.file_store import FileStore
from app.services.confirmation_gate import ConfirmationGate
from app.api.templates import TemplateJobInput,prepare_template_job,run_job,execute_job,project_job
from app.domain.models import Task,ImageCall,StoredFile

root=Path(__file__).resolve().parents[1]
out=root/'verification/detail-pages'
receipt=out/'beverage-catalog-v2-receipt.json'
settings=Settings();app=create_app(settings)
request=SimpleNamespace(app=app,state=SimpleNamespace(user_id='pilot'))
started=time.monotonic()
if receipt.exists():
    job_id=json.loads(receipt.read_text(encoding='utf-8'))['job_id']
    print(json.dumps({'job_id':job_id,'note':'Existing request; exporting only, no paid replay'}),flush=True)
else:
    source=Path('C:/Users/30290/Desktop/电商部署/微信图片_20260910112308_137_10.jpg')
    with app.state.session_factory() as session:
        file=FileStore(settings,session).save_generated(source.read_bytes(),user_id='pilot',original_name=source.name,suffix='.jpg',mime_type='image/jpeg')
        source_id=file.id;session.commit()
    job=prepare_template_job(TemplateJobInput(template_id='detail-beverage',product_name='东方树叶 黑乌龙',
        selling_points='原味茶饮料\n净含量900ml\n透明瓶身，绿色颈标，骆驼图案',reference_file_id=source_id,
        creative_brief='做一张京东淘宝风格完整饮品详情长图。以这张真实商品图为准，瓶型、银白瓶盖、绿色东方树叶颈标、米白标签、红色黑乌龙文字和骆驼图案必须保留。去掉电脑和桌面杂物，使用高级自然光、暖米色与深绿色，首屏商品视觉突出，后续瓶身细节与日常饮用氛围自然衔接。不要复制电脑屏幕内容，不虚构成分、功效或保障。不要擅自改变瓶内可见液位。',
        request_id='beverage-catalog-real-photo-20260910-v2'),request)
    job_id=job['id']
    receipt.write_text(json.dumps({'job_id':job_id,'source_id':source_id,'template_id':job['template_id'],'provenance':job['provenance']},ensure_ascii=False,indent=2),encoding='utf-8')
    with app.state.session_factory() as session:
        gate=job['confirmation']
        ConfirmationGate(session).approve(gate['id'],version=gate['version'],actor_id='pilot',idempotency_key='user-test-beverage-catalog-v2')
        session.commit()
    print(json.dumps({'job_id':job_id,'template':job['template_name'],'skill':job['provenance']['name'],'status':'dispatching'},ensure_ascii=False),flush=True)
    run_job(job_id,request,BackgroundTasks());execute_job(app,job_id,'pilot')

with app.state.session_factory() as session:
    task=session.get(Task,job_id)
    job=project_job(task,session,request)
    report={'job':job,'elapsed_seconds':round(time.monotonic()-started,2),'actual_cost_cny':None,'outputs':[]}
    for call in session.scalars(select(ImageCall).where(ImageCall.task_id==job_id)):
        store=FileStore(settings,session);file=session.get(StoredFile,call.output_file_id)
        original=store.resolve(file);dest=out/('beverage-catalog-v2'+original.suffix);shutil.copy2(original,dest)
        (out/'beverage-catalog-v2-prompt.txt').write_text(call.prompt,encoding='utf-8')
        quality=(call.usage_json or {}).get('text_quality',{})
        corrected=None
        if quality.get('corrected_file_id'):
            result=session.get(StoredFile,quality['corrected_file_id']);corrected=out/'beverage-catalog-v2-finished.png'
            shutil.copy2(store.resolve(result),corrected)
        report['outputs'].append({'original':str(dest),'corrected':str(corrected) if corrected else None,'latency_ms':call.latency_ms,'usage':call.usage_json})
    (out/'beverage-catalog-v2-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'job_id':job_id,'status':job['status'],'elapsed_seconds':report['elapsed_seconds'],'outputs':report['outputs']},ensure_ascii=False),flush=True)
