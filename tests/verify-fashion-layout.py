"""Re-layout existing image through production review; zero generation calls."""
import json,shutil
from pathlib import Path
from sqlalchemy import select
from app.main import create_app
from app.config import Settings
from app.domain.models import ImageCall,StoredFile
from app.services.text_quality import TextContract
from app.services.image_text_review import review_image
from app.services.file_store import FileStore

root=Path(__file__).resolve().parents[1]/'verification/detail-pages'
app=create_app(Settings())
with app.state.session_factory() as session:
    call=session.scalar(select(ImageCall).where(ImageCall.task_id=='de48038a-50d6-5b77-a23b-6979a1e9e2ba'))
    data=call.usage_json['text_quality']['contract']
    contract=TextContract.model_validate({**data,'layout_mode':'adaptive'})
    report=review_image(call,contract,app.state.settings,session,'pilot')
    session.commit()
    if report.get('corrected_file_id'):
        file=session.get(StoredFile,report['corrected_file_id'])
        shutil.copy2(FileStore(app.state.settings,session).resolve(file),root/'fashion-adaptive-v2.png')
    (root/'fashion-adaptive-review-v2.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'layout':report.get('layout'),'regions':[(r['id'],r['after']['status']) for r in report['regions']]},ensure_ascii=False))
