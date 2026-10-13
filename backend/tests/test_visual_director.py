import json
from types import SimpleNamespace
import pytest
from PIL import Image
from app.services.visual_director import VisualDirector, apply_review
from app.services.text_quality import TextContract
from test_template_library import setup

def contract():
    return TextContract.model_validate({'layout_mode':'adaptive','regions':[{'id':'title','text':'折叠伞','box':[.05,.05,.45,.15]}]})

def test_rejects_product_change_even_when_text_boxes_are_safe():
    with pytest.raises(ValueError,match='商品'):
        apply_review(contract(),{'product_status':'mismatch','issues':['按钮移位'],'protected_boxes':[[.5,.2,.9,.8]],'text_boxes':[{'id':'title','box':[.05,.05,.45,.15]}]})

def test_rejects_text_over_product_and_missing_copy():
    data={'product_status':'consistent','issues':[],'protected_boxes':[[.1,.1,.8,.9]],'text_boxes':[{'id':'title','box':[.05,.05,.45,.15]}]}
    with pytest.raises(ValueError):apply_review(contract(),data)
    data['text_boxes']=[]
    with pytest.raises(ValueError):apply_review(contract(),data)

def test_planning_call_cached_and_never_replayed_after_error(tmp_path):
    calls=[]
    def create(**kwargs):
        calls.append(kwargs)
        raise TimeoutError('provider uncertain')
    director=VisualDirector(SimpleNamespace(responses=SimpleNamespace(create=create)), 'test-model',tmp_path/'ledger.db')
    for _ in range(2):
        with pytest.raises(Exception):director.call('job:plan','plan',[Image.new('RGB',(100,100))])
    assert len(calls)==1

def test_accepted_review_preserves_frozen_copy():
    result=apply_review(contract(),{'product_status':'consistent','issues':[],'protected_boxes':[[.5,.2,.9,.8]],'text_boxes':[{'id':'title','box':[.05,.05,.45,.15]}]})
    assert result.regions[0].text=='折叠伞'
    assert result.layout_style=='planned'

def test_live_flow_discloses_two_analyses_and_blocks_bad_product(setup,monkeypatch):
    client,calls,file,app=setup
    app.state.settings.detail_visual_director_enabled=True
    vision=[]
    def create(**kwargs):
        vision.append(kwargs)
        body=({'identity_rules':'保留按钮在侧面','art_direction':'顶部场景'} if len(vision)==1 else
              {'product_status':'mismatch','issues':['按钮移动至端面'],'protected_boxes':[[.5,.2,.9,.8]],'text_boxes':[]})
        return SimpleNamespace(id='vision',output_text=json.dumps(body),usage=None)
    app.state.image_client.responses=SimpleNamespace(create=create)
    def must_not_typeset(*args):raise AssertionError('商品审核不通过不应排字')
    monkeypatch.setattr('app.services.image_text_review.review_image',must_not_typeset)
    job=client.post('/api/template-jobs',json={'template_id':'native-detail-v1','product_name':'折叠伞','selling_points':'银灰色',
        'reference_file_id':file['id'],'request_id':'director-test-1'}).json()
    assert job['visual_analysis_calls']==2
    assert not vision and not calls
    approval=job['confirmation']
    assert client.post(f"/api/confirmations/{approval['id']}/approve",json={'version':approval['version'],'idempotency_key':'director-approval'}).status_code==200
    url=f"/api/template-jobs/{job['id']}/run"
    assert client.post(url).status_code==202
    result=client.get('/api/template-jobs/'+job['id']).json()
    assert len(vision)==2 and len(calls)==1
    assert '保留按钮在侧面' in calls[0]['prompt']
    quality=result['images'][0]['text_quality']
    assert quality['product_review']['product_status']=='mismatch'
    assert not quality.get('corrected_url')
    client.post(url)
    assert len(vision)==2 and len(calls)==1

def test_planned_text_keeps_product_pixels_unchanged():
    from app.services.adaptive_layout import compose
    import numpy as np
    source=Image.new('RGB',(1000,1600),'#19222c')
    planned=apply_review(contract(),{'product_status':'consistent','issues':[],
        'protected_boxes':[[.5,.2,.9,.8]],'text_boxes':[{'id':'title','box':[.05,.05,.45,.18]}]})
    output,regions,report=compose(source,planned)
    assert report['status']=='candidate_checked'
    assert len(regions)==1
    assert np.array_equal(np.array(output)[320:1280,500:900],np.array(source)[320:1280,500:900])

def test_local_review_cannot_bypass_failed_product_gate():
    from app.services.image_text_review import review_image
    call=SimpleNamespace(usage_json={'visual_quality':{'status':'reviewed','product_status':'mismatch','issues':['结构改变']}})
    result=review_image(call,contract(),None,SimpleNamespace(flush=lambda:None),'pilot')
    assert result['status']=='needs_review' and not result.get('corrected_url')
