"""画面文案：**只从需求推导**（2026-09-16 用户定：这个功能冗余，应在写需求时完成）。

原来的设计里 `copy_mode` / `copy_text` 是**独立于需求的第二个真相来源**，会自相矛盾：
需求写「下面写限时 5 折」，面板却停在「不添加文案」→ 最终提示词里
  「用户需求：…写上限时 5 折」 与 「文案规则：不添加任何叠加文案」
同时存在，**面板赢，而用户看不见这场冲突**。

现在的口径：
  * 需求里明确给了要呈现的文字 → `exact`，逐字呈现；
  * 没给 → `none`，不添加叠加文案（商品自己已有的印字与标志保留）。

判据要保守 —— 认错的代价是把半句需求印到买家看的图上。
"""
from __future__ import annotations

import pytest

from app.creative_studio.copy import derive_copy, explain


@pytest.mark.parametrize('brief,expected', [
    # 引号里的内容 = 明确要呈现的文字（最可靠）
    ('促销海报，下面写“限时特惠”', ['限时特惠']),
    ('做张海报，标题是「开门红」', ['开门红']),
    ('详情模块，写上"三层加厚"', ['三层加厚']),
    # 没有引号时，靠动作词 + 紧跟内容
    ('海报，下面写 开业大酬宾', ['开业大酬宾']),
    ('主图，标题是 秋冬新款', ['秋冬新款']),
    # 多个：都要认出来，且保持出现顺序
    ('海报，上面写“新品首发”，下面写「5折起」', ['新品首发', '5折起']),
])
def test_quote_and_action_forms_are_recognised(brief, expected):
    assert derive_copy(brief)['copy_text'].split('\n') == expected


@pytest.mark.parametrize('brief', [
    # 「别加别的字」里的"字"不是要加的文案 —— 否定分句整句跳过
    '给这个保温杯做一张主图，杯身上印的 YUMMY 要看得清，别加别的字',
    '商品图，不要添加任何文字',
    '白底主图，无字模式',
    # 什么都没说
    '给我这个商品做张主图，白底，干净点',
    '做一个创意海报，超现实云朵',
])
def test_nothing_is_recognised_when_the_user_never_asked_for_text(brief):
    """这是最关键的一条：**没写就不许凭空造文案**。

    `'杯身上印的 YUMMY 要看得清'` 也在此列 —— YUMMY 是商品**已有的**印字，
    属于"保留实物印字"，`none` 模式本就写明「保留实物本身已有的印字与标志」。
    把它当 exact 会让模型在图上**再加一遍**。
    """
    derived = derive_copy(brief)
    assert derived['copy_mode'] == 'none'
    assert derived['copy_text'] == ''


def test_explain_tells_the_user_what_will_happen_and_why():
    """自动识别最怕变成黑箱：必须把"凭什么"一起给出来。"""
    exact = explain('海报，下面写“限时特惠”')
    assert exact['copy_mode'] == 'exact'
    assert '限时特惠' in exact['note']
    assert exact['evidence'], '要给出依据分句'

    nothing = explain('做一个创意海报，超现实云朵')
    assert '不添加叠加文案' in nothing['note']
    assert nothing['evidence'] == []


def test_compiler_derives_copy_and_ignores_whatever_the_client_sends():
    """编译器以需求为准；客户端再传 copy_mode/copy_text 也**不能**改变结果。

    这一条是这次改动的核心保证：不可能再出现"面板压过需求"。
    """
    from app.creative_studio.compiler import compile_design

    derived = compile_design({'brief': '海报，下面写“限时特惠”'})['selection']
    assert derived['copy_mode'] == 'exact' and derived['copy_text'] == '限时特惠'

    # 即使请求里塞了旧字段（老客户端 / 手工调用），也不生效
    forced = compile_design({'brief': '做一个创意海报，超现实云朵',
                             'copy_mode': 'exact', 'copy_text': '限时特惠'})['selection']
    assert forced['copy_mode'] == 'none' and forced['copy_text'] == '', \
        '需求里没有文案，客户端传的文案必须被忽略'

    # 反向也一样：需求里有文案，客户端说"不要文案"也不生效
    ignored = compile_design({'brief': '海报，下面写“限时特惠”',
                              'copy_mode': 'none', 'copy_text': ''})['selection']
    assert ignored['copy_mode'] == 'exact', '需求里有文案，客户端说不要也不算数'


def test_white_background_main_image_still_has_no_overlay_text():
    """白底主图不叠营销文字 —— 原有规则保留（这是平台惯例，也是模板规则）。"""
    from app.creative_studio.compiler import compile_design
    selection = compile_design({'brief': '白底主图，下面写“限时特惠”',
                                'template_id': 'hero-image', 'skill_id': 'main-image',
                                'asset_type': 'primary'})['selection']
    assert selection['copy_mode'] == 'none' and selection['copy_text'] == ''
