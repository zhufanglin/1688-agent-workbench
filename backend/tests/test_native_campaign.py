from app.services.template_catalog import get_template,compose_prompt
from app.services.native_campaign import inspect_copy
from PIL import Image
from test_template_library import setup
from app.domain.models import Task

def test_long_template_renders_copy_without_blank_canvas_instruction():
    template=get_template('detail-beverage')
    prompt,source=compose_prompt(template,'黑乌龙','净含量900ml',template['workflow'])
    assert '[NATIVE_CAMPAIGN_V1]' in prompt
    assert 'no promotional text, numbers' not in prompt
    assert 'later editable copy' not in prompt
    assert '黑乌龙' in prompt and '净含量900ml' in prompt

def test_inspection_never_changes_pixels_and_reports_missing_copy():
    source=Image.new('RGB',(100,200),'white');before=source.tobytes()
    report=inspect_copy(source,['黑乌龙','900ml'],reader=lambda image:[('黑乌龙',.99)])
    assert source.tobytes()==before
    assert report['status']=='needs_review' and report['repair_passes']==0
    assert report['regions'][1]['after']['status']=='missing'

def test_prepare_has_copy_but_no_fixed_boxes_or_repair_contract(setup):
    client,calls,file,app=setup
    job=client.post('/api/template-jobs',json={'template_id':'detail-beverage','product_name':'黑乌龙',
        'selling_points':'原味茶饮料','reference_file_id':file['id'],'request_id':'native-complete-1'}).json()
    with app.state.session_factory() as session:
        task=session.get(Task,job['id'])
        assert 'text_contract' not in task.input_json
        assert '黑乌龙' in task.input_json['native_copy']
        assert '"box"' not in task.input_json['agent_state']['entities']['prompt']
    assert not calls
