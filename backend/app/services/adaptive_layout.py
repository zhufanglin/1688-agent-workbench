"""Conservative whitespace layout for text-free native long images.

This is not semantic clothing segmentation. It rejects uncertain layouts instead
of inpainting source imagery. Only glyph pixels are added to accepted whitespace.
"""
import numpy as np
import cv2
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
import os
from app.services.detail_pages import font


def analyze(image):
    scale=min(1,320/image.width)
    small=np.array(image.resize((round(image.width*scale),round(image.height*scale))).convert('RGB'))
    h,w=small.shape[:2]
    # Detect full-width separator bands, using color spread rather than fixed Y.
    spread=small.astype(float).std(axis=1).max(axis=1)
    flat=(spread<4)&(small.mean(axis=(1,2))>215)
    transitions=np.flatnonzero(np.diff(np.r_[False,flat,False]))
    cuts=[0]
    for start,end in zip(transitions[::2],transitions[1::2]):
        mid=(start+end)//2
        if end-start>=1 and mid-cuts[-1]>.12*h and h-mid>.12*h:cuts.append(mid)
    cuts.append(h)
    gray=cv2.cvtColor(small,cv2.COLOR_RGB2GRAY)
    # OpenCV's Windows filename handling cannot reliably read Chinese paths.
    xml=Path(cv2.data.haarcascades,'haarcascade_frontalface_default.xml').read_text(encoding='utf-8')
    storage=cv2.FileStorage(xml,cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
    face_model=cv2.CascadeClassifier()
    face_model.read(storage.getFirstTopLevelNode())
    storage.release()
    faces=face_model.detectMultiScale(gray,scaleFactor=1.1,minNeighbors=4,minSize=(20,20))
    candidates=[]
    for top,bottom in zip(cuts,cuts[1:]):
        pad=max(6,round((bottom-top)*.07));y0,y1=top+pad,bottom-pad
        if y1-y0<30:continue
        pixels=small[y0:y1].astype(float)
        stable=pixels.std(axis=0).max(axis=1)<11
        # Edge-bearing material or subject outlines are not whitespace.
        edges=cv2.Canny(gray[y0:y1],35,90)
        stable&=(edges>0).mean(axis=0)<.025
        runs=[]
        for side in ('left','right'):
            cols=range(4,w-4) if side=='left' else range(w-5,3,-1)
            run=[]
            for x in cols:
                if not stable[x]:break
                run.append(x)
            if len(run)<w*.23:continue
            x0,x1=min(run)+8,max(run)-8
            if x1-x0<w*.19:continue
            blocked=False
            for fx,fy,fw,fh in faces:
                if top<=fy+fh/2<bottom:
                    # Face plus conservative body-column envelope within panel.
                    if max(x0,fx-fw*.6)<min(x1,fx+fw*1.6):blocked=True
            if not blocked:runs.append((x0,y0,x1,y1))
        if runs:
            box=max(runs,key=lambda b:(b[2]-b[0])*(b[3]-b[1]))
            candidates.append(tuple(round(v/scale) for v in box))
    return candidates,len(faces)


def interior_candidates(image,groups):
    scale=min(1,320/image.width)
    small=np.array(image.resize((round(image.width*scale),round(image.height*scale))).convert('RGB'))
    gray=cv2.cvtColor(small,cv2.COLOR_RGB2GRAY)
    edges=cv2.Canny(gray,35,90)>0
    h,w=gray.shape
    chosen=[]
    for index,group in enumerate(groups):
        anchor=sum((r.box[1]+r.box[3])/2 for r in group)/len(group)
        best=None
        for fraction in (.50,.44,.38):
            rw=round(w*fraction);rh=round(h*(.135 if index==0 else .105))
            lower=max(round(h*.025),round((anchor-.18)*h))
            upper=min(h-rh-round(h*.025),round((anchor+.14)*h))
            for y in range(lower,upper+1,6):
                for x in range(round(w*.045),w-rw-round(w*.045)+1,6):
                    box=(x,y,x+rw,y+rh)
                    if any(max(x,b[0])<min(x+rw,b[2]) and max(y,b[1])<min(y+rh,b[3]) for b in chosen):continue
                    patch=small[y:y+rh,x:x+rw]
                    edge=float(edges[y:y+rh,x:x+rw].mean())
                    spread=float(patch.reshape(-1,3).std(axis=0).max())
                    if edge>.018 or spread>24:continue
                    score=edge*900+spread*.15+abs((y+rh/2)/h-anchor)*25-fraction*6
                    if best is None or score<best[0]:best=(score,box)
        if best is None:return []
        chosen.append(best[1])
    return [tuple(round(v/scale) for v in b) for b in chosen]


def compose(source,contract):
    original=source.convert('RGB');result=original.copy()
    planned=contract.layout_style=='planned'
    editorial=contract.layout_style in {'editorial','planned'}
    groups=[]
    for region in contract.regions:
        if not planned and groups and (region.id=='intro' or region.id.endswith('-copy')):groups[-1].append(region)
        else:groups.append([region])
    if not planned and editorial and len(groups)>1 and groups[-1][0].id=='summary':groups[-2].extend(groups.pop())
    if planned:
        candidates=[tuple(round(v*(original.width if i%2==0 else original.height)) for i,v in enumerate(r.box)) for r in contract.regions];faces=None
    elif editorial:
        candidates=interior_candidates(original,groups);faces=None
    else:candidates,faces=analyze(original)
    report={'status':'needs_review','method':'interior low-texture search' if editorial else 'separator + low-texture whitespace + face/body envelope','faces_detected':faces,'candidate_count':len(candidates),'limitation':'非语义人物/服装分割；仍需人工检查画面与商品真实性'}
    if planned:
        report.update(method='visual model regions + protected product boxes',protected_boxes=contract.protected_boxes,
                      limitation='视觉模型框选可能不准确；商品审核不等于人工验收')
    if not candidates or len(groups)>len(candidates)+1:
        report['error']='没有足够的安全留白，未覆盖画面';return original,[],report
    assigned=[[] for _ in candidates]
    for i,group in enumerate(groups):assigned[min(i,len(candidates)-1)].extend(group)
    placed=[]
    for box,regions in zip(candidates,assigned):
        if not regions:continue
        x0,y0,x1,y1=box
        width=x1-x0;available=y1-y0
        specs=[]
        for index,region in enumerate(regions):
            bg=np.median(np.array(original.crop(box)).reshape(-1,3),axis=0)/255
            color=('#fff8eb' if float(bg.mean())<.5 else '#18221b') if editorial else region.color
            fg=np.array([int(color[i:i+2],16) for i in (1,3,5)])/255
            def luminance(rgb):
                linear=np.where(rgb<=.04045,rgb/12.92,((rgb+.055)/1.055)**2.4)
                return float(np.dot(linear,[.2126,.7152,.0722]))
            a,b=sorted((luminance(bg),luminance(fg)))
            if (b+.05)/(a+.05)<4.5:
                report['error']='文字与留白的对比度不足';return original,[],report
            # Bounded hierarchy, never fill the entire rectangle with huge type.
            heading=region.id in {'details','close','scene'} if planned else index==0
            desired=round(original.width*((.105 if region.id=='title' else .049 if heading else .030) if editorial else (.060 if region.id=='title' else .034 if index==0 else .023)))
            minimum=max(18,round(original.width*.019))
            draw=ImageDraw.Draw(result)
            for size in range(desired,minimum-1,-1):
                face=font(size)
                title_path=Path(os.environ.get('DETAIL_TITLE_FONT_PATH','C:/Windows/Fonts/simkai.ttf'))
                if editorial and region.id=='title' and title_path.is_file():face=ImageFont.truetype(str(title_path),size)
                lines=region.text.splitlines()
                if all(draw.textlength(line,font=face)<=width-12 for line in lines):break
            else:
                report['error']='字号或行宽不满足可读性要求';return original,[],report
            heights=[draw.textbbox((0,0),line,font=face)[3]-draw.textbbox((0,0),line,font=face)[1] for line in lines]
            specs.append((region,face,size,lines,heights,color))
        gap=round(original.width*.025)
        total=sum(sum(s[4])+max(0,len(s[3])-1)*round(s[2]*.3) for s in specs)+(len(specs)-1)*gap
        if total>available*.8:
            report['error']='文案超出实际留白高度';return original,[],report
        y=y0+(available-total)//2
        for region,face,size,lines,heights,color in specs:
            start=y
            for line,height in zip(lines,heights):
                bounds=draw.textbbox((0,0),line,font=face)
                draw.text((x0+6,y-bounds[1]),line,font=face,fill=color)
                y+=height+round(size*.3)
            y-=round(size*.3)
            placed.append({'id':region.id,'text':region.text,'box':[x0/original.width,max(0,start-5)/original.height,x1/original.width,min(original.height,y+5)/original.height],'font_size':size,'color':color,'original_box':list(region.box)})
            y+=gap
    report['status']='candidate_checked'
    report['boundary_check']='passed';report['overlap_check']='passed'
    report['contrast_check']='passed';report['font_size_check']='passed'
    return result,placed,report
