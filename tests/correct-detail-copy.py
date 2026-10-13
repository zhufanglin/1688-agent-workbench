"""User-approved local font correction of three manually verified copy regions."""
from pathlib import Path
import json
from PIL import Image,ImageDraw,ImageFont,ImageChops

ROOT=Path(__file__).resolve().parents[1]/'verification/detail-pages'
source=Image.open(ROOT/'direct-long-v1.jpg').convert('RGB')
result=source.copy()
patches=[
    {'box':(187,1798,498,1856),'text':'细看瓶身图案','size':48,'xy':(195,1807)},
    {'box':(130,2437,291,2484),'text':'工作间隙','size':36,'xy':(140,2442)},
    {'box':(319,2437,479,2484),'text':'朋友小聚','size':36,'xy':(330,2442)},
]
for item in patches:
    x0,y0,x1,y1=item['box']
    # Sample clean rows above/below the letters, avoiding adjacent vertical rules.
    # Replace antialiased glyph fringes too, with a narrow feather at the boundary.
    top=[[sum(source.getpixel((x,y))[c] for y in range(y0-5,y0))/5 for c in range(3)] for x in range(x0,x1)]
    bottom=[[sum(source.getpixel((x,y))[c] for y in range(y1,y1+5))/5 for c in range(3)] for x in range(x0,x1)]
    for y in range(y0,y1):
        for x in range(x0,x1):
            pixel=source.getpixel((x,y))
            t=(y-y0)/(y1-y0)
            alpha=min(1,(x-x0+1)/3,(x1-x)/3,(y-y0+1)/3,(y1-y)/3)
            result.putpixel((x,y),tuple(round(pixel[c]*(1-alpha)+(top[x-x0][c]*(1-t)+bottom[x-x0][c]*t)*alpha) for c in range(3)))
    scale=4
    layer=Image.new('RGBA',((x1-x0)*scale,(y1-y0)*scale))
    draw=ImageDraw.Draw(layer)
    font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',item['size']*scale)
    draw.text(((item['xy'][0]-x0)*scale,(item['xy'][1]-y0)*scale),item['text'],font=font,fill=(18,20,15,255),anchor='lt')
    layer=layer.resize((x1-x0,y1-y0),Image.Resampling.LANCZOS)
    result.paste(layer,(x0,y0),layer)

allowed=Image.new('L',source.size,0)
draw=ImageDraw.Draw(allowed)
for item in patches:
    x0,y0,x1,y1=item['box'];draw.rectangle((x0,y0,x1-1,y1-1),fill=255)
diff=ImageChops.difference(source,result)
outside=diff.copy();outside.paste((0,0,0),(0,0),allowed)
assert outside.getbbox() is None,'Unexpected change outside approved text boxes'
output=ROOT/'direct-long-v1-text-corrected.png'
result.save(output)
result.crop((100,1750,700,1920)).save(ROOT/'text-corrected-pack.png')
result.crop((80,2380,700,2520)).save(ROOT/'text-corrected-scene.png')
(ROOT/'text-correction-review.json').write_text(json.dumps({'source':'direct-long-v1.jpg','output':output.name,'dimensions':list(result.size),'method':'manual text verification + real Chinese font replacement','font':'Microsoft YaHei','patches':patches,'pixels_outside_patch_boxes_changed':0,'new_model_calls':0,'limitation':'Bottle microtext unchanged; full OCR pipeline not implemented'},ensure_ascii=False,indent=2),encoding='utf-8')
print(output)
