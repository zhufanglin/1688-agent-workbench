"""Independent local OCR and bounded deterministic typography correction.

Never sends expected copy to OCR. Never claims packaging or whole-image accuracy.
"""
from functools import lru_cache
from threading import Lock
import re
from typing import Literal
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field, ConfigDict, model_validator
from app.services.detail_pages import font


class TextRegion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1,max_length=64)
    text: str = Field(min_length=1,max_length=160)
    box: tuple[float,float,float,float]
    color: str = Field(default='#18221b',pattern=r'^#[0-9a-fA-F]{6}$')
    # Manual review can force replacement of malformed glyphs OCR reads correctly.
    force_render: bool = False

    @model_validator(mode='after')
    def validate_box(self):
        x0,y0,x1,y1=self.box
        if not (0<=x0<x1<=1 and 0<=y0<y1<=1):
            raise ValueError('文字区域必须是0到1之间的有效坐标')
        return self


class TextContract(BaseModel):
    model_config = ConfigDict(extra='forbid')
    regions: list[TextRegion] = Field(min_length=1,max_length=40)
    layout_mode: Literal['fixed','adaptive'] = 'fixed'
    layout_style: Literal['classic','editorial','planned'] = 'classic'
    protected_boxes: list[tuple[float,float,float,float]] = Field(default_factory=list,max_length=30)

    @model_validator(mode='after')
    def no_overlap(self):
        for box in self.protected_boxes:
            if not (0<=box[0]<box[2]<=1 and 0<=box[1]<box[3]<=1):raise ValueError('商品保护框无效')
            for region in self.regions:
                if max(box[0],region.box[0])<min(box[2],region.box[2]) and max(box[1],region.box[1])<min(box[3],region.box[3]):
                    raise ValueError('文字覆盖商品保护区域')
        seen=set()
        for i,a in enumerate(self.regions):
            if a.id in seen:raise ValueError('文字区域编号重复')
            seen.add(a.id)
            for b in self.regions[:i]:
                if max(a.box[0],b.box[0])<min(a.box[2],b.box[2]) and max(a.box[1],b.box[1])<min(a.box[3],b.box[3]):
                    raise ValueError('文字区域不能重叠')
        return self


def normalized(text):
    # Whitespace is layout, but punctuation, units and all glyphs stay significant.
    return re.sub(r'\s+','',text)


def check(expected, observations):
    actual=''.join(text for text,_ in observations)
    confidence=min((float(score) for _,score in observations),default=0)
    status=('missing' if not observations else 'uncertain' if confidence<.90 else
            'match' if normalized(expected)==normalized(actual) else 'mismatch')
    return {'expected':expected,'observed':actual,'confidence':round(confidence,4),'status':status}


_ocr_lock=Lock()


@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=2,inter_op_num_threads=2)


def recognize(image):
    import numpy as np
    # Explicit RGB->BGR; RapidOCR ndarray input uses OpenCV channel ordering.
    with _ocr_lock:
        if image.width>image.height*2:
            rows,_=engine()(np.array(image.convert('RGB'))[:,:,::-1].copy(),use_det=False,use_cls=False)
            return [(row[0],float(row[1])) for row in (rows or [])]
        rows,_=engine()(np.array(image.convert('RGB'))[:,:,::-1].copy())
    rows=rows or []
    rows.sort(key=lambda row:(round(min(p[1] for p in row[0])/15),min(p[0] for p in row[0])))
    return [(row[1],float(row[2])) for row in rows]


def pixel_box(region,image):
    x0,y0,x1,y1=region.box
    return (round(x0*image.width),round(y0*image.height),round(x1*image.width),round(y1*image.height))


def typeset(image, region):
    """Render only in a reserved copy region; retain all exterior pixels exactly."""
    box=pixel_box(region,image)
    crop=image.crop(box).convert('RGB')
    if min(crop.size)<24:raise ValueError('文字区域太小')
    import cv2
    import numpy as np
    pixels=np.array(crop)
    # Restore a quiet copy background from its border. Only use this on reserved
    # marketing-copy areas, never on product labels or textured product regions.
    border=np.concatenate((pixels[0],pixels[-1],pixels[:,0],pixels[:,-1]))
    bg=np.median(border,axis=0).astype(np.uint8)
    distance=np.max(np.abs(pixels.astype(float)-bg),axis=2)
    mask=(distance>38).astype(np.uint8)*255
    mask=cv2.dilate(mask,np.ones((5,5),np.uint8))
    cleaned=cv2.inpaint(pixels,mask,5,cv2.INPAINT_TELEA)
    canvas=Image.fromarray(cleaned)
    draw=ImageDraw.Draw(canvas)
    lines=region.text.splitlines()
    for size in range(min(220,int(crop.height*.8)),11,-1):
        face=font(size)
        height=sum(draw.textbbox((0,0),line,font=face)[3]-draw.textbbox((0,0),line,font=face)[1] for line in lines)+(len(lines)-1)*round(size*.25)
        if height<=crop.height-8 and all(draw.textlength(line,font=face)<=crop.width-12 for line in lines):break
    else:raise ValueError('文案无法放入区域')
    y=(crop.height-height)//2
    for line in lines:
        bounds=draw.textbbox((0,0),line,font=face)
        draw.text((6,y-bounds[1]),line,font=face,fill=region.color)
        y+=bounds[3]-bounds[1]+round(size*.25)
    image.paste(canvas,box)


def process(source, contract, reader=recognize):
    if contract.layout_mode=='adaptive':
        try:
            from app.services.adaptive_layout import compose
            result,placed,layout=compose(source,contract)
        except Exception:
            return source.convert('RGB').copy(),{'status':'unavailable','repair_passes':0,'paid_calls':0,'regions':[],'layout':{'status':'unavailable','error':'版面检测不可用，未改动原图'},'packaging_status':'unverified'}
        report={'version':2,'status':'needs_review','packaging_status':'unverified','repair_passes':0,'paid_calls':0,'regions':[],'layout':layout}
        if layout['status']!='candidate_checked':return result,report
        try:
            for item in placed:
                region=TextRegion(id=item['id'],text=item['text'],box=item['box'])
                after=check(region.text,reader(result.crop(pixel_box(region,result))))
                report['regions'].append({**item,'before':{'expected':region.text,'observed':'','status':'not_drawn'},'after':after,'repaired':True})
            report['repair_passes']=1
            if all(r['after']['status']=='match' for r in report['regions']):report['status']='marketing_verified'
        except Exception:
            report['status']='unavailable'
        return result,report
    result=source.convert('RGB').copy()
    report={'version':1,'status':'checking','packaging_status':'unverified','repair_passes':0,'paid_calls':0,'regions':[]}
    try:
        for region in contract.regions:
            before=check(region.text,reader(result.crop(pixel_box(region,result))))
            report['regions'].append({'id':region.id,'box':list(region.box),'before':before,'after':before,'repaired':False})
    except Exception:
        report['status']='unavailable';report['error']='本地文字识别不可用，未通过检查'
        return result,report
    for region,item in zip(contract.regions,report['regions']):
        if item['before']['status']=='match' and not region.force_render:continue
        try:
            typeset(result,region)
            item['repaired']=True
            report['repair_passes']=1
            item['after']=check(region.text,reader(result.crop(pixel_box(region,result))))
        except Exception:
            item['after']={'status':'repair_failed','expected':region.text}
    report['status']='marketing_verified' if all(item['after']['status']=='match' for item in report['regions']) else 'needs_review'
    report['scope']='仅校验已锁定文字区域；OCR不能保证笔画形态或包装文字正确'
    return result,report
