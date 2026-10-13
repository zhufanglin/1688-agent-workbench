"""Five-screen detail plan and deterministic copy layout, no model/network calls."""
from io import BytesIO
from pathlib import Path
import os

from PIL import Image, ImageDraw, ImageFont, ImageOps

# Adapted from xinghe-ecommerce-detail: page roles, visual rhythm, identity locks.
# User requested editable typesetting and a stitched long page; skill defaults
# for eight directly-generated 3:4 screens do not apply to this product adapter.
DESIGN_RULES = '''Plan for buyer needs, one visual proof per module. A unified warm ivory,
forest green and natural amber palette, premium Chinese ecommerce editorial photography.
Vary full-product hero, medium detail, close-up and lifestyle composition. Never repeat
the same centered product poster. Lock silhouette, color, material, label placement and
proportions from the reference; do not invent ingredients, accessories or test results.
Use believable contact shadows, scale and lighting. This call creates visual material
only; the application adds readable Chinese copy. No added text or badges in the image.'''

ROLES = ['品牌首屏','核心卖点','商品细节','使用场景','规格参数']
SHOTS = [
    'Hero editorial scene, complete product on the right, foreground texture and atmospheric natural depth. Keep the left half calm and uncluttered for headline.',
    'Medium close view of the actual product surface and visible material, product on left, soft natural light, calm ivory right for copy. Do not fabricate ingredients.',
    'Close-up of a real identifiable component or label, subject on right, precise physical structure, warm ivory negative space on left.',
    'Lifestyle scene appropriate to the product facts, complete recognizable product on right, realistic supporting surface, softly blurred environment, room for copy on left.',
]
HEIGHTS = [800,550,550,600,500]


def plan(name, points, parameters):
    bullets = [line.strip() for line in points.splitlines() if line.strip()]
    return [{'role':role,'title':title,'body':body,'attempt':1} for role,title,body in zip(ROLES,
        [name,bullets[0][:32] if bullets else '看见商品特点','细节，值得细看','融入日常生活','商品参数'],
        ['\n'.join(bullets[:3]),'\n'.join(bullets[1:]) or (bullets[0] if bullets else ''),'从外观，到细节','',parameters])]


def font(size):
    candidates = [os.environ.get('DETAIL_FONT_PATH',''), 'C:/Windows/Fonts/msyh.ttc',
                  '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc']
    for path in candidates:
        if path and Path(path).is_file(): return ImageFont.truetype(path,size)
    raise RuntimeError('缺少中文字体，请设置 DETAIL_FONT_PATH 为中文字体文件路径')


def wrapped(draw, content, xy, width, size, color, max_lines):
    face=font(size); lines=[]; line=''
    for char in content:
        if char=='\n' or (line and draw.textlength(line+char,font=face)>width):
            lines.append(line);line='' if char=='\n' else char
        else: line+=char
    if line: lines.append(line)
    if len(lines)>max_lines: raise ValueError('文案超出排版区域，请缩短当前屏文字后重新预览')
    for i,line in enumerate(lines): draw.text((xy[0],xy[1]+i*(size+12)),line,font=face,fill=color)


def render(modules, pictures, *, draft=False):
    screens=[]
    for i,(module,height) in enumerate(zip(modules,HEIGHTS)):
        canvas=Image.new('RGB',(1000,height),'#f5f1e7')
        draw=ImageDraw.Draw(canvas)
        picture=pictures[i]
        left_image=i==1
        image_box=(0,0,580,height) if left_image else (420,0,1000,height)
        if picture:
            with Image.open(picture) as source:
                source=ImageOps.exif_transpose(source).convert('RGB')
                # Contain rather than crop: preserve cap, base and product geometry.
                fitted=ImageOps.contain(source,(580,height),Image.Resampling.LANCZOS)
                canvas.paste(fitted,(image_box[0]+(580-fitted.width)//2,(height-fitted.height)//2))
        elif draft:
            draw.rounded_rectangle((image_box[0]+30,50,image_box[2]-30,height-50),radius=24,fill='#e3e7dc')
            draw.text((image_box[0]+100,height//2),'画面待生成',font=font(32),fill='#547066')
        else: raise ValueError('还有画面未生成，不能导出成品')
        # Solid editorial copy panel keeps typography readable against any output.
        x=580 if left_image else 40
        draw.rounded_rectangle((x-18,32,x+390,height-32),radius=20,fill='#f5f1e7')
        draw.rounded_rectangle((x,58,x+190,104),radius=23,fill='#075342')
        draw.text((x+18,65),module['role'],font=font(25),fill='white')
        wrapped(draw,module['title'],(x,135),365,48 if i==0 else 38,'#163d30',3)
        y=340 if i==0 else 295
        if i==4: y=215
        wrapped(draw,module['body'],(x,y),360,24,'#303c35',max(1,(height-y-45)//36))
        draw.rectangle((0,height-8,1000,height),fill='white')
        screens.append(canvas)
    result=Image.new('RGB',(1000,sum(HEIGHTS)),'white'); y=0
    for screen in screens: result.paste(screen,(0,y));y+=screen.height
    return result,screens


def png(image):
    output=BytesIO();image.save(output,format='PNG');return output.getvalue()
