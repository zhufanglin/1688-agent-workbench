import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from app.services.ecommerce_generation.contracts import JobRequest, Plan, Review, quality, prefer
from app.services.ecommerce_generation.store import JobStore, Conflict


def request(**kw):
    return JobRequest(request_id='one', reference_file_id='original', brief='做一个月饼电商图', **kw)


def plan():
    return Plan(category='food', identity=['圆形金棕月饼'], unknowns=['馅料'], art_direction='暖金',
                copy=[{'id':'title','text':'月圆饼香'}, {'id':'caption','text':'共赏此刻。'}])


def review(**kw):
    return Review(product_status='consistent', layout_status='consistent', issues=[],
                  text=[{'id':'title','box':[0,.1,1,.2],'observed':'月圆饼香','legible':True},
                        {'id':'caption','box':[0,.3,1,.4],'observed':'共赏此刻。','legible':True}], **kw)


def test_sku_requires_confirmed_data_and_no_arbitrary_paths():
    with pytest.raises(ValidationError): request(image_type='sku')
    with pytest.raises(ValidationError): request(max_iterations=9)
    with pytest.raises(ValidationError): request(reference_path='C:/secret')
    assert request(image_type='sku', sku_label='单枚').sku_label=='单枚'


def test_quality_requires_both_ocr_and_visual_and_complete_regions():
    rows=[{'box':[[0,10],[100,10],[100,20],[0,20]],'text':'月圆饼香','confidence':.99},
          {'box':[[0,30],[100,30],[100,40],[0,40]],'text':'共赏此刻。','confidence':.99}]
    q=quality(plan(),review(),rows,(100,100))
    assert q['passed']
    bad=review();bad.text[1].observed='共尝此刻。'
    assert not quality(plan(),bad,rows,(100,100))['passed']
    bad=review();bad.text.pop()
    with pytest.raises(ValueError):quality(plan(),bad,rows,(100,100))


def test_ocr_index_localization_preserves_wrapped_lines_without_global_matching():
    rows=[{'box':[[0,10],[100,10],[100,20],[0,20]],'text':'月圆饼香','confidence':.99},
          {'box':[[0,30],[100,30],[100,40],[0,40]],'text':'共赏','confidence':.99},
          {'box':[[0,42],[100,42],[100,50],[0,50]],'text':'此刻。','confidence':.99}]
    r=review();r.text[0].ocr_indices=[0];r.text[1].ocr_indices=[1,2]
    assert quality(plan(),r,rows,(100,100))['passed']
    r.text[1].ocr_indices=[0,1,2]
    with pytest.raises(ValueError):quality(plan(),r,rows,(100,100))
    bad=review();bad.text[1].box=(0,.1,1,.2)
    with pytest.raises(ValueError):quality(plan(),bad,rows,(100,100))


def test_review_boxes_are_derived_from_real_ocr_not_model_pixel_units():
    from app.services.ecommerce_generation.contracts import canonical_review
    data=review().model_dump()
    rows=[{'box':[[0,10],[100,10],[100,20],[0,20]],'text':'月圆饼香','confidence':.99},
          {'box':[[0,30],[100,30],[100,40],[0,40]],'text':'共赏此刻。','confidence':.99}]
    for i,x in enumerate(data['text']):x.update(box=[0,100,200,300],ocr_indices=[i])
    r=canonical_review(data,rows,(100,100))
    assert r.text[0].box==(0,.1,1,.2)
    assert quality(plan(),r,rows,(100,100))['passed']


def test_regression_never_overwrites_best():
    best={'matched_ids':['a'], 'product_status':'consistent','layout_status':'consistent','issues':['typo'],'passed':False}
    assert not prefer(best,{**best,'matched_ids':['b','c']})
    assert not prefer(best,{**best,'matched_ids':['a','b'],'product_status':'mismatch'})
    assert prefer(best,{**best,'matched_ids':['a','b'],'issues':[]})


def test_store_owner_idempotency_atomic_claim_and_recovery(tmp_path):
    s=JobStore(tmp_path)
    first,created=s.create('alice',request().model_dump())
    assert created
    same,created=s.create('alice',request().model_dump())
    assert not created and first['id']==same['id']
    with pytest.raises(Conflict):s.create('alice',{**request().model_dump(),'brief':'different'})
    assert s.get(first['id'],'bob') is None
    with ThreadPoolExecutor(2) as ex:
        outcomes=list(ex.map(lambda _:s.claim(first['id']),range(2)))
    assert sum(outcomes)==1
    s.recover()
    assert s.get(first['id'],'alice')['status']=='interrupted'
    assert not s.claim(first['id'])


def test_provider_json_no_replay_and_error_redaction(tmp_path):
    from types import SimpleNamespace
    from app.services.ecommerce_generation.provider import Providers
    calls=[]
    def fail(**kw):
        calls.append(kw);raise RuntimeError('secret-do-not-log')
    settings=SimpleNamespace(ecommerce_vision_model='vision')
    p=Providers(settings,vision_client=SimpleNamespace(responses=SimpleNamespace(create=fail)),image_client=object())
    with pytest.raises(RuntimeError):p.json_call(tmp_path/'call','hello',[])
    with pytest.raises(FileExistsError):p.json_call(tmp_path/'call','hello',[])
    assert len(calls)==1
    assert 'secret-do-not-log' not in (tmp_path/'call/report.json').read_text()


@pytest.mark.parametrize('image_type,size',[('main','1024x1024'),('detail','1440x3120'),('sku','1024x1024')])
def test_engine_autonomous_iteration_and_candidate_selection(tmp_path,image_type,size):
    from PIL import Image
    from app.services.ecommerce_generation.engine import Engine
    p=tmp_path/'source.png';Image.new('RGB',(100,100),'white').save(p)
    image_sizes=[]
    class Provider:
        settings=type('Settings',(),{'ecommerce_image_model':'gpt-image-2.5'})()
        def plan(self,*a):return plan()
        def image(self,directory,prompt,refs,size):
            image_sizes.append(size)
            directory.mkdir();out=directory/'output-0.png';Image.new('RGB',(100,100),'white').save(out);return out
        def review(self,directory,*a):return review()
    count=[]
    def ocr(path):
        count.append(path)
        return [{'box':[[0,10],[100,10],[100,20],[0,20]],'text':'月圆饼香','confidence':.99},
                {'box':[[0,30],[100,30],[100,40],[0,40]],'text':'共赏此刻。' if len(count)>1 else '共尝此刻。','confidence':.99}]
    s=JobStore(tmp_path/'jobs');j,_=s.create('alice',request(max_iterations=2,image_type=image_type,size=size,
        sku_label='单枚' if image_type=='sku' else None).model_dump())
    Engine(s,Provider(),lambda path,owner:'file-'+path.parent.name,ocr=ocr).run(j['id'],p)
    result=s.get(j['id'],'alice')
    assert result['status']=='completed' and len(result['attempts'])==2
    assert result['selected']==1
    assert image_sizes==[size,size]
    Engine(s,Provider(),lambda *a:None,ocr=ocr).run(j['id'],p)
    assert len(count)==2


@pytest.mark.parametrize('image_type',['main','detail','sku'])
def test_type_specific_prompt_has_frozen_copy_and_no_historical_references(image_type):
    from app.services.ecommerce_generation.engine import image_prompt
    r=request(image_type=image_type,sku_label='单枚' if image_type=='sku' else None)
    text=image_prompt(r,plan(),'1440x3120' if image_type=='detail' else '1024x1024')
    assert '月圆饼香' in text
    assert {'main':'主图','detail':'长图','sku':'SKU图'}[image_type] in text


def test_review_failure_preserves_paid_candidate_and_never_replays(tmp_path):
    from PIL import Image
    from app.services.ecommerce_generation.engine import Engine
    src=tmp_path/'source.png';Image.new('RGB',(20,20)).save(src)
    calls=[]
    class P:
        def plan(self,*a):return plan()
        def image(self,directory,*a):
            calls.append(1);directory.mkdir();out=directory/'output-0.png';out.write_bytes(src.read_bytes());return out
        def review(self,*a):raise ValueError('sensitive provider response')
    s=JobStore(tmp_path/'jobs');j,_=s.create('alice',request().model_dump())
    e=Engine(s,P(),lambda *a:'saved-file',ocr=lambda p:[])
    e.run(j['id'],src);e.run(j['id'],src)
    result=s.get(j['id'])
    assert calls==[1] and result['status']=='failed_or_uncertain'
    assert result['attempts'][0]['file_id']=='saved-file'
    assert 'sensitive' not in json.dumps(result)
