import pytest
from PIL import Image,ImageDraw,ImageChops
from app.services.adaptive_layout import compose
from app.services.text_quality import TextContract


def brief():
    return TextContract.model_validate({'layout_mode':'adaptive','regions':[
        {'id':'title','text':'白衬衫','box':[.05,.1,.4,.2]},
        {'id':'intro','text':'简约通勤','box':[.05,.22,.4,.3]},
        {'id':'details','text':'细节展示','box':[.55,.6,.9,.7]}]})


def test_layout_follows_blank_side_and_preserves_image_outside_text():
    image=Image.new('RGB',(800,1200),'#eeeeee');draw=ImageDraw.Draw(image)
    # Dense foreground deliberately switches side in the second panel.
    for x in range(400,800,12):draw.line((x,0,x,585),fill='black',width=5)
    for x in range(0,400,12):draw.line((x,615,x,1200),fill='black',width=5)
    output,placed,report=compose(image,brief())
    assert report['status']=='candidate_checked'
    assert placed[0]['box'][2]<.5
    assert placed[-1]['box'][0]>.5
    diff=ImageChops.difference(image,output)
    for item in placed:
        x0,y0,x1,y1=item['box'];diff.paste((0,0,0),(round(x0*800),round(y0*1200),round(x1*800),round(y1*1200)))
    assert diff.getbbox() is None


def test_no_blank_space_does_not_paint_over_foreground():
    image=Image.effect_noise((800,1200),80).convert('RGB')
    output,placed,report=compose(image,brief())
    assert report['status']=='needs_review' and placed==[]
    assert ImageChops.difference(image,output).getbbox() is None


def test_font_overflow_fails_without_partial_output():
    data=brief().model_dump();data['regions'][0]['text']='非常长的标题'*20
    output,placed,report=compose(Image.new('RGB',(300,400),'white'),TextContract.model_validate(data))
    assert report['status']=='needs_review'
