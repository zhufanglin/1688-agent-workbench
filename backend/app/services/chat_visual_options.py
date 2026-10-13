"""Readable choices for ambiguous requests; choices never execute a model."""
OPTIONS = (
    ('创意商品主图', '做一张白底商品主图'),
    ('国内商品详情图', '制作一张商品详情图\n商品名称：\n商品类型：'),
    ('跨境详情模块', '做一张跨境详情图'),
    ('亚马逊 A+ 首屏', '做一张亚马逊A+首屏'),
    ('真人模特展示', '做一张真人模特图'),
    ('参考图二创', '做一张参考图二创'),
    ('生活场景图', '做一张生活场景图'),
    ('保留商品换背景', '给商品换背景'),
)

def selection_reply(content):
    return {'type':'chat','text':'我可以按用途匹配已接入的 Skill 设计规则。你想制作哪一类图片？选择后补充商品名称即可；有参考图二创需求时，还需要说明哪张是商品图、哪张是风格图。',
            'template_selection_request':True,'detail_request':content,
            'visual_skill_options':[{'label':label,'prompt':prompt} for label,prompt in OPTIONS]}
