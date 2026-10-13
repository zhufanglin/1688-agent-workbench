from studio.compiler import compile_design


def test_long_page_uses_xinghe_instead_of_single_aplus_module():
    c=compile_design({'brief':'做一张淘宝商品详情长图','size':'1440x3120'})
    assert c['provenance']['design_strategy']['name']=='xinghe-ecommerce-detail-ark'
    assert 'Buyer Demand Map' in c['prompt']
    assert '本次只制作一个A+模块' not in c['prompt']
    assert '完整详情长图' in c['prompt']


def test_main_keeps_white_background_and_uses_xinghe():
    c=compile_design({'brief':'白底主图'})
    assert c['provenance']['design_strategy']['name']=='xinghe-ecommerce-creative-image-ark'
    assert c['selection']['copy_mode']=='none'
    assert '纯白背景' in c['prompt']


def test_long_handoff_selects_long_size_without_paid_routing():
    from studio.handoff_planner import plan_handoff
    from studio.contracts import Handoff
    from studio.config import Settings
    def forbidden():raise AssertionError('unnecessary routing call')
    result=plan_handoff(Handoff(brief='做一张淘宝商品详情长图'),Settings(vision_key='fake'),forbidden)
    assert result['size']=='1440x3120'
    assert result['skill_id']=='detail-page'
    assert result['copy_mode']=='auto'
