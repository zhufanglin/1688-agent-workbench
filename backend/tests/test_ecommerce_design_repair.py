import pytest

from app.services.ecommerce_generation.contracts import Plan
from app.services.ecommerce_generation.engine import correction
from test_ecommerce_generation import request, plan


def test_internal_section_labels_blocked_before_image_spend():
    from app.services.ecommerce_generation.provider import validate_buyer_copy
    bad = plan().model_copy(deep=True)
    bad.copy[0].text = '首屏展示'
    with pytest.raises(ValueError, match='internal_design_label'):
        validate_buyer_copy(bad)
    validate_buyer_copy(plan())


def test_correction_can_repair_layout_without_freezing_bad_composition():
    text = correction(request(), plan(), {'layout_status':'mismatch',
        'product_status':'consistent', 'matched_ids':['title'],
        'fields':[{'id':'caption','expected':'共赏此刻。','observed':'错字','status':'mismatch'}],
        'issues':['局部特写重复整机，缺少近景']})
    assert '保持当前画面设计、主体位置与全部文案' not in text
    assert '允许调整问题区域的构图和摄影尺度' in text
    assert '共赏此刻。' in text


def test_candidate_rejection_has_specific_reason_without_weakening_quality():
    from app.services.ecommerce_generation.contracts import selection_reason
    base = {'matched_ids':['a'],'product_status':'consistent','layout_status':'consistent','issues':['错字'],'passed':False}
    assert selection_reason(base,{**base,'matched_ids':['b']}) == 'text_regression'
    assert selection_reason(base,{**base,'matched_ids':['a','b'],'product_status':'mismatch'}) == 'product_unverified'
    assert selection_reason(base,{**base,'matched_ids':['a','b']}) == 'improved'


def test_engine_records_why_it_stopped(tmp_path):
    from PIL import Image
    from app.services.ecommerce_generation.engine import Engine
    from app.services.ecommerce_generation.store import JobStore
    from test_ecommerce_generation import review
    source=tmp_path/'source.png';Image.new('RGB',(100,100)).save(source)
    class Provider:
        def plan(self,*args):return plan()
        def image(self,directory,*args):
            directory.mkdir();out=directory/'out.png';out.write_bytes(source.read_bytes());return out
        def review(self,*args):return review()
    store=JobStore(tmp_path/'jobs');job,_=store.create('u',request(max_iterations=3).model_dump())
    Engine(store,Provider(),lambda *a:'file',ocr=lambda p:[]).run(job['id'],source)
    result=store.get(job['id'])
    assert len(result['attempts']) == 2
    assert result['status'] == 'needs_review'
    assert result['stop_reason'] == 'no_improvement'
    assert result['attempts'][1]['selection_reason'] == 'no_improvement'
    assert result['outcome_message']
