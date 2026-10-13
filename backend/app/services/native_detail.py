"""One-canvas layout with copy frozen before image generation."""
from app.services.text_quality import TextContract

DESIGN_RULES='''Create one finished visual campaign on a continuous portrait canvas.
Lead with an immersive hero: prominent complete product, credible scene depth,
foreground texture, directional light and a strong headline area integrated into
the scene. Follow with different scales: tactile macro detail, recognizable
component close-up, and an appropriate lifestyle scene. Keep one campaign palette,
but vary crop, perspective, product scale and text location. Let scenes transition
naturally, with occasional thin accent rules; never make equal-sized catalog rows,
repeated blank side columns or a white studio contact sheet. Choose the scene from
the actual product and supplied brief. Preserve product identity and visible facts;
do not invent unseen mechanisms, performance demonstrations or specifications.
Provide compact calm image areas for later typography (sky, soft-focus wall,
shadows), including interior positions. Do not draw marketing text yourself.'''
TEMPLATE={'id':'native-detail-v1','name':'一张详情长图','workflow':'native-detail','size':'1440x3120','input_requirements':['商品原图','名称'],'prompt_rule':DESIGN_RULES}


def locked_copy(name,points):
    facts=[line.strip() for line in points.splitlines() if line.strip()]
    # All product-specific copy comes verbatim from the brief; no inferred specs.
    rows=[('title',name,[.07,.08,.48,.17]),
          ('intro',facts[0] if facts else '商品展示',[.07,.19,.49,.25]),
          ('details','看见商品细节',[.53,.32,.94,.38]),
          ('details-copy',facts[1] if len(facts)>1 else '从外观，到细节',[.53,.40,.94,.45]),
          ('close','细节展示',[.07,.49,.46,.54]),
          ('close-copy','\n'.join(facts[2:]) if len(facts)>2 else '看见真实商品',[.07,.56,.46,.61]),
          ('scene','融入日常生活',[.07,.68,.49,.74]),
          ('summary',name,[.50,.85,.94,.92])]
    return TextContract.model_validate({'layout_mode':'adaptive','layout_style':'editorial','regions':[{'id':key,'text':copy,'box':box} for key,copy,box in rows]})
