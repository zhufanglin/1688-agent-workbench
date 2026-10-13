"""Shared catalog selection. Ambiguity never silently selects a generic layout."""
import re
from app.services.template_catalog import catalog,get_template


def select_template(text):
    explicit=re.findall(r'模板\s*[:：]\s*([^\n，。；]+)',text)
    templates=catalog()['templates']
    if explicit:
        key=explicit[-1].strip()
        return next((t for t in templates if key in {t['id'],t['name']}),None)
    named=[t for t in templates if t['id'] in text or t['name'] in text]
    if len(named)==1:return named[0]
    if named:return None
    specialists=[id for id,pattern in [('reference-remix-preview',r'二创|参考图.*(?:复刻|风格|迁移)'),
        ('amazon-aplus-preview',r'亚马逊.*A\+|Amazon.*A\+|A\+'),
        ('crossborder-preview',r'跨境.*详情'),('model-white-preview',r'模特图|试穿|上身图|模特.*上身'),
        ('background-edit-preview',r'换背景'),('scene-preview',r'场景图|生活氛围图')] if re.search(pattern,text,re.I)]
    if specialists:return get_template(specialists[0]) if len(specialists)==1 else None
    detail=bool(re.search(r'详情|长图|京东|淘宝|天猫',text))
    if detail:
        matches=[id for id,pattern in [('detail-beverage',r'茶饮|乌龙|饮品|饮料|果汁|咖啡'),
            ('detail-fashion',r'女装|连衣裙|衬衫|穿搭|服装'),
            ('detail-household',r'伞|日用品|保温杯|水杯|收纳|灯具'),
            ('detail-beauty',r'美妆|护肤|口红|洗护'),('detail-food',r'食品|零食|饼干|礼盒食品'),
            ('detail-appliance',r'家电|电器|吸尘器|电饭煲')] if re.search(pattern,text)]
        return get_template(matches[0]) if len(matches)==1 else None
    choices=[id for id,pattern in [('studio-white',r'白底|纯白'),('studio-material',r'材质.*主图'),
        ('desk-daylight',r'办公桌'),('kitchen-morning',r'厨房'),('color-podium',r'展台'),('warm-gift',r'礼赠|礼物')] if re.search(pattern,text)]
    return get_template(choices[0]) if len(choices)==1 else None


def selection_message():
    return '请说明商品类型或选择模板（例如回复“模板：detail-fashion”）。可选：'+ '；'.join(t['name']+'（'+t['id']+'）' for t in catalog()['templates'])
