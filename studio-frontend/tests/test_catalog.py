import importlib
import importlib.util
import pytest


def compiler():
    assert importlib.util.find_spec('studio.compiler'), '需要实现真实的模板与技能编译器'
    return importlib.import_module('studio.compiler')


def test_catalog_has_real_resources_and_licenses():
    c = compiler().catalog()
    assert len(c['templates']) == 25
    assert len(c['skills']) == 5
    assert all(x['source_hash'] and x['source'] for x in c['templates'] + c['skills'])


def test_selected_skill_changes_actual_prompt_and_provenance():
    c = compiler()
    a = c.compile_design(dict(brief='给这个小猪做商品图', template_id='creative-concept', skill_id='social-post', size='1440x1800'))
    b = c.compile_design(dict(brief='给这个小猪做商品图', template_id='creative-concept', skill_id='ad-creative', size='1440x1800'))
    assert a['prompt'] != b['prompt']
    assert a['selection']['skill_id'] == 'social-post'
    assert a['provenance']['skill_hash'] != b['provenance']['skill_hash']
    assert '超现实' in a['prompt']


def test_explicit_selection_wins_and_auto_maps_intent():
    c = compiler()
    explicit = c.compile_design(dict(brief='想做一张促销海报', template_id='detail-macro', skill_id='main-image'))
    assert explicit['selection']['template_id'] == 'detail-macro'
    auto = c.compile_design(dict(brief='一张云朵创意社媒图', template_id='auto', skill_id='auto'))
    assert auto['selection']['template_id'] == 'creative-concept'
    assert auto['selection']['skill_id'] == 'social-post'


def test_no_text_and_exact_copy_are_distinct():
    c = compiler()
    no = c.compile_design(dict(brief='白底图', template_id='hero-image', skill_id='main-image', copy_mode='none'))
    assert '不添加任何叠加文案' in no['prompt']
    assert no['selection']['asset_type'] == 'primary'
    fixed = c.compile_design(dict(brief='卖点图', template_id='infographic', skill_id='main-image', copy_mode='exact', copy_text='可爱，刚刚好'))
    assert '可爱，刚刚好' in fixed['prompt']
    assert fixed['selection']['asset_type'] == 'infographic'
    with pytest.raises(ValueError):
        c.compile_design(dict(brief='白底', template_id='hero-image', skill_id='main-image', copy_mode='exact', copy_text='促销'))


def test_unknown_ids_and_empty_exact_copy_rejected():
    c = compiler()
    with pytest.raises(ValueError): c.compile_design(dict(brief='图', template_id='../secret'))
    with pytest.raises(ValueError): c.compile_design(dict(brief='图', copy_mode='exact', copy_text=''))


def test_reference_roles_reach_prompt_and_single_scope_is_explicit():
    c = compiler()
    result = c.compile_design(dict(brief='模特侧面', template_id='model-showcase', skill_id='multi-angle', asset_type='side', references=[{'file_id':'a','role':'product','note':'正面'}, {'file_id':'b','role':'model','note':'人物'}]))
    assert '参考图1' in result['prompt'] and '参考图2' in result['prompt']
    assert '正面' in result['prompt'] and '人物' in result['prompt']
    assert '只生成一张' in result['prompt']
