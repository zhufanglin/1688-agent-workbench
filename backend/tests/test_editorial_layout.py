from PIL import Image,ImageDraw
from app.services.text_quality import TextContract
from app.services.adaptive_layout import compose


def test_editorial_finds_interior_area_and_uses_light_text_on_dark():
    image=Image.effect_noise((1000,1600),85).convert('RGB')
    ImageDraw.Draw(image).rectangle((250,100,800,620),fill='#18222c')
    contract=TextContract.model_validate({'layout_mode':'adaptive','layout_style':'editorial','regions':[
        {'id':'title','text':'折叠伞','box':[.1,.08,.45,.17]},
        {'id':'intro','text':'简约出行','box':[.1,.19,.45,.25]}]})
    output,placed,report=compose(image,contract)
    assert report['status']=='candidate_checked'
    assert placed[0]['box'][0]>.2 and placed[0]['box'][2]<.81
    assert placed[0]['font_size']>=70
    assert placed[0]['color']=='#fff8eb'
