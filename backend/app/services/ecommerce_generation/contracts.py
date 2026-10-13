from typing import Literal
import unicodedata
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .model_options import ModelId, sizes


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')


class JobRequest(Strict):
    model_id: ModelId = 'configured-default'
    request_id: str=Field(min_length=1,max_length=100)
    generation_mode: Literal['reference','text']='reference'
    reference_file_id: str | None=Field(default=None,min_length=1,max_length=100)
    brief: str=Field(min_length=1,max_length=3000)
    image_type: Literal['main','detail','sku']='detail'
    style: str=Field(default='auto',max_length=300)
    confirmed_facts: list[str]=Field(default_factory=list,max_length=20)
    sku_label: str | None=Field(default=None,max_length=80)
    max_iterations: int=Field(default=2,ge=0,le=4)
    size: str | None=Field(default=None,max_length=30)
    configuration_revision: str | None=Field(default=None,max_length=100)
    conversation_id: str | None=Field(default=None,min_length=1,max_length=100)

    @model_validator(mode='after')
    def validate_facts(self):
        if not self.brief.strip():raise ValueError('请描述这张图片的制作需求')
        if self.generation_mode=='reference' and not (self.reference_file_id or '').strip():
            raise ValueError('参考图生图需要一张商品原图')
        if self.generation_mode=='text' and self.reference_file_id is not None:
            raise ValueError('纯文生图不能附带参考图，请移除参考图或切回参考图生图')
        expected='1440x3120' if self.image_type=='detail' else '1024x1024'
        if self.size is None:self.size=expected
        if self.size not in sizes(self.model_id,self.image_type):raise ValueError('所选模型不支持此尺寸，请明确选择支持的尺寸')
        if any(not s.strip() or len(s)>300 for s in self.confirmed_facts):raise ValueError('商品资料过长或为空')
        if self.image_type=='sku' and not (self.sku_label or '').strip():raise ValueError('SKU图需要已确认的规格名称 sku_label')
        return self


class ApprovalRequest(Strict):
    version: int=Field(strict=True,ge=1)


class CandidateReviewRequest(Strict):
    decision: Literal['accepted','rejected']
    version: int=Field(strict=True,ge=1)


class Copy(Strict):
    id: str=Field(pattern=r'^[a-zA-Z0-9_-]{1,40}$')
    text: str=Field(min_length=1,max_length=80)
    role: Literal['title','body']='body'


class Plan(Strict):
    category: Literal['food','fashion','electronics','toy','accessory','home','other']
    identity: list[str]=Field(min_length=1,max_length=20)
    unknowns: list[str]=Field(default_factory=list,max_length=20)
    art_direction: str=Field(min_length=1,max_length=4000)
    copy: list[Copy]=Field(min_length=1,max_length=16)

    @model_validator(mode='after')
    def unique_copy(self):
        if len({x.id for x in self.copy})!=len(self.copy):raise ValueError('duplicate copy id')
        return self


class LocatedText(Strict):
    id: str
    box: tuple[float,float,float,float]
    observed: str=Field(max_length=200)
    legible: bool
    ocr_indices: list[int]=Field(default_factory=list,max_length=20)

    @model_validator(mode='after')
    def valid_box(self):
        a,b,c,d=self.box
        if not (0<=a<c<=1 and 0<=b<d<=1):raise ValueError('invalid normalized box')
        return self


class Review(Strict):
    product_status: Literal['consistent','mismatch','uncertain']
    layout_status: Literal['consistent','mismatch','uncertain']
    issues: list[str]=Field(max_length=20)
    text: list[LocatedText]=Field(min_length=1,max_length=16)


def canonical_review(data,rows,canvas):
    from copy import deepcopy
    from .regional_qa import bounds
    data=deepcopy(data);w,h=canvas
    for item in data.get('text',[]):
        indices=item.get('ocr_indices',[])
        if not isinstance(indices,list) or any(type(i) is not int or i<0 or i>=len(rows) for i in indices):
            raise ValueError('invalid OCR indices')
        if indices:
            boxes=[bounds(rows[i]) for i in indices]
            item['box']=[max(0,min(b[0] for b in boxes)/w),max(0,min(b[1] for b in boxes)/h),
                         min(1,max(b[2] for b in boxes)/w),min(1,max(b[3] for b in boxes)/h)]
    return Review.model_validate(data)


def norm(s):
    return ''.join(unicodedata.normalize('NFKC',s).split())


def quality(plan,review,rows,canvas):
    from .regional_qa import assess
    ids=[x.id for x in review.text]
    if len(ids)!=len(set(ids)) or set(ids)!={x.id for x in plan.copy}:raise ValueError('incomplete text localization')
    for i,a in enumerate(review.text):
        for b in review.text[i+1:]:
            if min(a.box[2],b.box[2])>max(a.box[0],b.box[0]) and min(a.box[3],b.box[3])>max(a.box[1],b.box[1]):
                raise ValueError('overlapping text localization')
    boxes={x.id:x for x in review.text};w,h=canvas
    manifest={'canvas':[w,h],'min_confidence':.9,'fields':[
        {'id':x.id,'expected':x.text,'kind':'overlay','rect':[v*(w if i%2==0 else h) for i,v in enumerate(boxes[x.id].box)]}
        for x in plan.copy]}
    if any(x.ocr_indices for x in review.text):
        used=set();fields=[]
        for spec in manifest['fields']:
            indices=boxes[spec['id']].ocr_indices
            if any(i<0 or i>=len(rows) or i in used for i in indices) or len(indices)!=len(set(indices)):
                raise ValueError('invalid or reused OCR row index')
            used.update(indices)
            selected=[rows[i] for i in indices]
            # Read the specific spatial lines assigned by vision, including wrapped lines.
            # No matching against an undifferentiated whole-page string.
            if selected:
                from .regional_qa import bounds
                bs=[bounds(r) for r in selected]
                spec={**spec,'rect':[min(b[0] for b in bs)-1,min(b[1] for b in bs)-1,max(b[2] for b in bs)+1,max(b[3] for b in bs)+1]}
            fields.extend(assess(selected,{'fields':[spec],'min_confidence':.9})['fields'])
        audit={'fields':fields,'matched_count':sum(f['status']=='matched' for f in fields),'field_count':len(fields),
               'unassigned_rows':[r for i,r in enumerate(rows) if i not in used],'visual_review_required':True,'scope':'Vision-assigned unique OCR line indices'}
    else:
        audit=assess(rows,manifest)
    matched=[x['id'] for x in audit['fields'] if x['status']=='matched' and boxes[x['id']].legible and norm(boxes[x['id']].observed)==norm(x['expected'])]
    # Unassigned OCR is never silently dismissed as decorative or packaging text.
    extra=[r['text'] for r in audit['unassigned_rows']]
    issues=review.issues+(['未分配文字：'+', '.join(extra)] if extra else [])
    passed=len(matched)==len(plan.copy) and review.product_status=='consistent' and review.layout_status=='consistent' and not issues
    return {**audit,'matched_ids':matched,'product_status':review.product_status,'layout_status':review.layout_status,
            'issues':issues,'passed':passed,'vision_review':review.model_dump(),
            'notice':'自动模型审核与OCR通过不等于真实商品百分百还原或人工验收。'}


def prefer(best,candidate):
    return selection_reason(best,candidate)=='improved'


def selection_reason(best,candidate):
    old=set(best['matched_ids']);new=set(candidate['matched_ids'])
    if old-new:return 'text_regression'
    if candidate['product_status']!='consistent':return 'product_unverified'
    if candidate['layout_status']!='consistent':return 'layout_unverified'
    if len(candidate['issues'])>len(best['issues']):return 'more_issues'
    improved=bool(new-old) or candidate['passed'] and not best['passed'] or (
        best['product_status']!='consistent' or best['layout_status']!='consistent')
    return 'improved' if improved else 'no_improvement'
