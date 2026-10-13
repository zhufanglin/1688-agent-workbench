import pytest
from PIL import Image, ImageChops
from pydantic import ValidationError
from app.services.text_quality import TextContract, check, process


def contract():
    return TextContract.model_validate({'regions':[{'id':'title','text':'黑乌龙','box':[.1,.1,.9,.4]}]})


def test_contract_rejects_bad_boxes_and_overlapping_regions():
    with pytest.raises(ValidationError):
        TextContract.model_validate({'regions':[{'id':'x','text':'x','box':[.8,0,.2,1]}]})
    with pytest.raises(ValidationError):
        TextContract.model_validate({'regions':[{'id':'a','text':'a','box':[0,0,1,1]},{'id':'b','text':'b','box':[0,0,1,1]}]})


def test_exact_text_and_confidence_are_required():
    assert check('黑乌龙',[('黑鸟龙',.99)])['status']=='mismatch'
    assert check('黑乌龙',[('黑乌龙',.3)])['status']=='uncertain'
    assert check('900ml',[('500ml',.99)])['status']=='mismatch'
    assert check('黑乌龙',[])['status']=='missing'


def test_correction_is_bounded_and_rechecked():
    source=Image.new('RGB',(600,600),'#f0e9dd')
    calls=[]
    def read(image):
        calls.append(1)
        return [('黑鸟龙' if len(calls)==1 else '黑乌龙',.99)]
    output, report=process(source,contract(),read)
    assert len(calls)==2
    assert report['status']=='marketing_verified'
    assert report['packaging_status']=='unverified'
    assert report['repair_passes']==1
    diff=ImageChops.difference(source,output)
    assert diff.getbbox() is not None
    diff.paste((0,0,0),(60,60,540,240))
    assert diff.getbbox() is None


def test_failed_recheck_does_not_retry_forever():
    _,report=process(Image.new('RGB',(600,600),'white'),contract(),lambda image:[('黑鸟龙',.99)])
    assert report['status']=='needs_review'
    assert report['repair_passes']==1


def test_missing_ocr_does_not_claim_success():
    def failed(image):raise RuntimeError('unavailable')
    _,report=process(Image.new('RGB',(600,600),'white'),contract(),failed)
    assert report['status']=='unavailable'
    assert report['repair_passes']==0


def test_generation_automatically_uses_frozen_contract(tmp_path,monkeypatch):
    from test_images import build_service
    from app.services.image_service import ImageGenerateRequest
    service,session,task,images=build_service(tmp_path)
    task.input_json={'text_contract':contract().model_dump(mode='json')}
    session.commit()
    reviewed=[]
    def review(call,locked,*args):
        reviewed.append((call.output_file_id,locked.regions[0].text))
    monkeypatch.setattr('app.services.image_text_review.review_image',review)
    output=service.generate(ImageGenerateRequest(task_id=task.id,prompt='电商长图',size='1440x3120',quality='high',slot_key='main'),actor_id='pilot')
    assert reviewed==[(output.file_id,'黑乌龙')]
    assert len(images.generate_requests)==1
    session.close()


def test_review_api_is_owned_and_idempotent(tmp_path,monkeypatch):
    import base64
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from test_images import build_service
    from app.main import create_app
    from app.services.image_service import ImageGenerateRequest
    from app.services.detail_pages import png
    service,session,task,images=build_service(tmp_path)
    images.generate=lambda **kw:SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(png(Image.new('RGB',(600,600),'white'))).decode())],usage={})
    output=service.generate(ImageGenerateRequest(task_id=task.id,prompt='image',size='1440x3120',quality='high',slot_key='main'),actor_id='pilot')
    session.commit()
    app=create_app(service.settings,image_client=SimpleNamespace(images=images))
    processed=[]
    def fake(source,locked):
        processed.append(1)
        return source.copy(),{'status':'needs_review','regions':[],'repair_passes':0}
    monkeypatch.setattr('app.services.image_text_review.process',fake)
    with TestClient(app) as client:
        url=f'/api/images/{output.image_call_id}/text-review'
        assert client.post('/api/images/missing/text-review',json=contract().model_dump(mode='json')).status_code==404
        first=client.post(url,json=contract().model_dump(mode='json'))
        second=client.post(url,json=contract().model_dump(mode='json'))
        assert first.status_code==200 and first.json()==second.json()
        assert len(processed)==1
        assert client.get(url).json()['status']=='needs_review'
    session.close()
