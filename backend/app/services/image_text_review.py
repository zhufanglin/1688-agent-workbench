"""Persist local quality results separately from provider originals."""
from hashlib import sha256
from PIL import Image
from app.domain.models import StoredFile
from app.services.file_store import FileStore
from app.services.detail_pages import png
from app.services.text_quality import process


def review_image(call,contract,settings,session,user_id):
    # A local OCR endpoint cannot override a failed/uncertain product review.
    visual=(call.usage_json or {}).get('visual_quality')
    if visual and visual.get('product_status')!='consistent':
        report={'status':'needs_review','packaging_status':'unverified','regions':[],
                'product_review':{k:v for k,v in visual.items() if k not in {'plan','review'}},
                'layout':{'status':'needs_review','error':'商品视觉审核未通过，保留原图'}}
        call.usage_json={**call.usage_json,'text_quality':report}
        session.flush()
        return report
    fingerprint=sha256(('quality-v6:'+call.output_file_id+contract.model_dump_json()).encode()).hexdigest()
    previous=(call.usage_json or {}).get('text_quality')
    if previous and previous.get('fingerprint')==fingerprint and previous.get('status')!='unavailable':return previous
    store=FileStore(settings,session)
    original=session.get(StoredFile,call.output_file_id)
    if not original or original.user_id!=user_id:raise LookupError('图片不存在')
    with Image.open(store.resolve(original)) as source:
        result,report=process(source,contract)
    report.update({'fingerprint':fingerprint,'original_file_id':original.id,'contract':contract.model_dump(mode='json')})
    if any(region['repaired'] for region in report['regions']):
        corrected=store.save_generated(png(result),user_id=user_id,original_name='文字校正版.png')
        report['corrected_file_id']=corrected.id
        report['corrected_url']=f'/api/files/{corrected.id}/content'
    call.usage_json={**(call.usage_json or {}),'text_quality':report}
    # Text verification is not product or design approval.
    call.accepted=False
    call.review_status='pending'
    session.flush()
    return report
