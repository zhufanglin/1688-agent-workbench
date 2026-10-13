"""Exactly one user-requested B correction; no automatic repeat."""
from run import ROOT, settings, save
import time, json, shutil, hashlib
from PIL import Image
from app.services.ecommerce_generation.provider import Providers
from app.services.ecommerce_generation.contracts import JobRequest, Plan, quality, selection_reason
from app.services.ecommerce_generation.engine import correction, read_ocr

base=ROOT/'B-xinghe'
meta=json.loads((base/'provenance.json').read_text(encoding='utf-8'))
assert settings.ecommerce_image_model==meta['image_model']
assert settings.ecommerce_image_provider==meta['provider']
folder=base/'iteration-1';folder.mkdir(exist_ok=False)
req=JobRequest.model_validate_json((base/'request.json').read_text(encoding='utf-8'))
plan=Plan.model_validate_json((base/'plan.json').read_text(encoding='utf-8'))
old=json.loads((base/'quality.json').read_text(encoding='utf-8'))
refs=[base/'result.png',base/'original.jpg']
save(folder/'provenance.json',{'parent':str(base),'skill':meta['skill'],'image_model':meta['image_model'],'max_corrections':1,'references':[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in refs]})
p=Providers(settings);start=time.monotonic();result={'status':'running'}
try:
    prompt=correction(req,plan,old)+'\n检查报告可能包含OCR误读：对于报告提到的文字，先与冻结文案逐字核对；已正确的字不要误改。保留B版已有场景、配色、标题层级和图文位置。'
    print('B correction submitted',flush=True)
    path=p.image(folder/'image-1',prompt,refs,req.size)
    shutil.copyfile(path,folder/'result.png')
    result['image']=str(folder/'result.png');save(folder/'result.json',result)
    print('B correction saved; reviewing',flush=True)
    rows=read_ocr(path);save(folder/'ocr.json',rows)
    review=p.review(folder/'review-1',req,plan,refs[1],path,rows)
    with Image.open(path) as im:audit=quality(plan,review,rows,im.size)
    save(folder/'quality.json',audit)
    result.update(status='auto_passed' if audit['passed'] else 'needs_review',selection_reason=selection_reason(old,audit),matched=len(audit['matched_ids']),total=len(plan.copy),issues=audit['issues'])
except Exception as e:
    result.update(status='failed_or_uncertain',error_type=type(e).__name__)
finally:
    p.close()
    result['wall_seconds']=round(time.monotonic()-start,2)
    result['calls']=[{'stage':f.parent.name,**json.loads(f.read_text(encoding='utf-8'))} for f in sorted(folder.glob('*/report.json'))]
    result['actual_cost']=None
    save(folder/'result.json',result)
    print(json.dumps(result,ensure_ascii=False),flush=True)
