"""Run local, zero-paid-call quality pipeline on the latest real long-image task."""
import json,shutil,time
from pathlib import Path
from sqlalchemy import select
from app.main import create_app
from app.config import Settings
from app.domain.models import ImageCall,StoredFile
from app.services.text_quality import TextContract
from app.services.image_text_review import review_image
from app.services.file_store import FileStore

root=Path(__file__).resolve().parents[1]/'verification/detail-pages'
# Normalized reserved copy areas for the approved sample layout. Product-label
# regions are deliberately not declared as marketing copy or auto-retouched.
rows=[
('brand','东方树叶',[.155,.022,.398,.057]),
('title','黑乌龙',[.10,.073,.47,.128]),
('subtitle','原味茶饮料',[.13,.132,.46,.162]),
('tagline','一口茶饮，片刻悠然',[.105,.175,.48,.197]),
('volume','900ml瓶装',[.07,.243,.22,.26]),
('camel','骆驼图案',[.225,.243,.355,.26]),
('daily','日常茶饮',[.36,.243,.49,.26]),
('neck','瓶颈细节',[.697,.298,.854,.32]),
('green','熟悉的绿标',[.522,.32,.816,.345]),
('clear','清晰的品牌',[.522,.347,.816,.374]),
('brand2','东方树叶',[.522,.392,.673,.413]),
('tea','黑乌龙茶饮料',[.522,.413,.74,.433]),
('pack','包装设计',[.103,.465,.275,.487]),
('camel-title','骆驼印记',[.13,.492,.366,.521]),
('recognition','一眼识别',[.13,.522,.366,.551]),
('look','细看瓶身图案',[.13,.568,.343,.588]),
('design','感受包装设计',[.13,.588,.343,.609]),
('daily2','日常茶饮',[.105,.65,.274,.672]),
('day','为日常',[.13,.672,.277,.702]),
('moment','留一刻茶时间',[.13,.702,.443,.733]),
('work','工作间隙',[.09,.773,.195,.788]),
('friends','朋友小聚',[.218,.773,.325,.788]),
('table','餐桌时光',[.343,.773,.45,.788]),
('params','商品参数',[.51,.828,.66,.849]),
('brand-param','品牌｜东方树叶',[.5,.851,.892,.876]),
('name-param','品名｜黑乌龙',[.5,.877,.837,.903]),
('volume-param','净含量｜900ml',[.5,.903,.847,.931]),
('footer','东方树叶·黑乌龙',[.284,.963,.716,.988]),
]
regions=[{'id':key,'text':value,'box':box,'force_render':key=='title',
          'color':'#f8f3e7' if key in {'brand','neck','pack','daily2','params','footer'} else '#241c14'} for key,value,box in rows]
# Align fixture boxes to independently detected lines, rather than rounded visual estimates.
detected=json.loads((root/'ocr-layout-v1.json').read_text(encoding='utf-8'))
line_indices={'brand':0,'title':2,'subtitle':4,'tagline':5,'neck':8,'green':9,'clear':10,'brand2':12,'tea':13,'pack':14,'camel-title':15,'recognition':16,'look':17,'design':18,'daily2':19,'day':21,'moment':22,'params':24,'name-param':27,'volume-param':28,'footer':29}
for region in regions:
    if region['id'] in line_indices:
        points=detected[line_indices[region['id']]][0]
        region['box']=[(min(p[0] for p in points)-1)/1440,(min(p[1] for p in points)-1)/3120,(max(p[0] for p in points)+1)/1440,(max(p[1] for p in points)+1)/3120]
    if region['id']=='brand-param':region['box']=[720/1440,2657/3120,1230/1440,2733/3120]
contract=TextContract.model_validate({'regions':regions})
(root/'text-contract-v1.json').write_text(contract.model_dump_json(indent=2),encoding='utf-8')
app=create_app(Settings())
started=time.monotonic()
with app.state.session_factory() as session:
    call=session.scalar(select(ImageCall).where(ImageCall.task_id=='5a3524bd-d1b6-50fe-9a39-53e982110a8d'))
    report=review_image(call,contract,app.state.settings,session,'pilot')
    session.commit()
    if report.get('corrected_file_id'):
        file=session.get(StoredFile,report['corrected_file_id'])
        shutil.copy2(FileStore(app.state.settings,session).resolve(file),root/'automatic-text-v1.png')
    (root/'automatic-text-review-v1.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'elapsed':round(time.monotonic()-started,2),'regions':[(r['id'],r['before']['status'],r['after']['status'],r['after'].get('observed')) for r in report['regions']]},ensure_ascii=False))
