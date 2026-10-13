from fastapi.testclient import TestClient
from studio.api import create_app
from studio.config import Settings

def test_handoff_does_not_create_or_approve_job(tmp_path):
    with TestClient(create_app(data_dir=tmp_path, settings=Settings())) as client:
        response=client.post('/api/handoffs',json={'brief':'京东商品图','references':[]})
        assert response.status_code==200
        ident=response.json()['id']
        for _ in range(2):
            assert client.get('/api/handoffs/'+ident).json()['brief']=='京东商品图'
        assert client.get('/api/jobs').json()['items']==[]
        assert client.post('/api/handoffs',json={'brief':'图','approve':True}).status_code==422

def test_upload_reference_survives_handoff(tmp_path):
    import io
    from PIL import Image
    raw=io.BytesIO();Image.new('RGB',(8,8),'red').save(raw,format='PNG')
    with TestClient(create_app(data_dir=tmp_path,settings=Settings())) as client:
        image=client.post('/api/files',files={'file':('product.png',raw.getvalue(),'image/png')}).json()
        response=client.post('/api/handoffs',json={'brief':'京东图','references':[{'file_id':image['id'],'role':'product'}]})
        draft=client.get('/api/handoffs/'+response.json()['id']).json()
        assert draft['references'][0]['file_id']==image['id']
        assert client.get(draft['references'][0]['url']).content==raw.getvalue()
        assert client.get('/api/jobs').json()['items']==[]

def test_white_product_recipe_is_concrete_and_needs_no_model(tmp_path):
    with TestClient(create_app(data_dir=tmp_path,settings=Settings(vision_key='test'),provider_factory=lambda: (_ for _ in ()).throw(AssertionError('unnecessary model call')))) as client:
        response=client.post('/api/handoffs',json={'brief':'你去帮我做一个小满coffee的白底图'})
        assert response.status_code==200
        draft=client.get('/api/handoffs/'+response.json()['id']).json()
        assert (draft['template_id'],draft['skill_id'],draft['asset_type'])==('hero-image','main-image','primary')
        assert draft['copy_mode']=='none' and draft['size']=='1024x1024'
        assert draft['planning']['missing']
        assert client.get('/api/jobs').json()['items']==[]


def test_model_selects_valid_recipe_and_copy(tmp_path):
    class Planner:
        def json_call(self,prompt,refs):
            assert '小满coffee' in prompt and refs==[]
            return dict(template_id='poster-banner',skill_id='ad-creative',asset_type='hero',copy_mode='exact',copy_text='小满coffee',size='1440x1800',reason='竖版品牌海报，突出用户给出的名称。'),None
    with TestClient(create_app(data_dir=tmp_path,settings=Settings(vision_key='test'),provider_factory=Planner)) as client:
        response=client.post('/api/handoffs',json={'brief':'给小满coffee做一张海报'})
        assert response.status_code==200
        draft=client.get('/api/handoffs/'+response.json()['id']).json()
        assert draft['copy_text']=='小满coffee' and draft['copy_mode']=='exact'
        assert draft['template_id']=='poster-banner' and draft['planning']['source']=='model'
        assert client.get('/api/jobs').json()['items']==[]


def test_invalid_model_recipe_does_not_create_job(tmp_path):
    class Planner:
        def json_call(self,*args):return dict(template_id='invented',skill_id='main-image',asset_type='primary',copy_mode='none',size='1024x1024',reason='test'),None
    with TestClient(create_app(data_dir=tmp_path,settings=Settings(vision_key='test'),provider_factory=Planner)) as client:
        assert client.post('/api/handoffs',json={'brief':'做咖啡海报'}).status_code==422
        assert client.get('/api/jobs').json()['items']==[]


def test_unsupported_explicit_size_is_not_silently_replaced(tmp_path):
    with TestClient(create_app(data_dir=tmp_path,settings=Settings())) as client:
        assert client.post('/api/handoffs',json={'brief':'做一张白底图 800x800'}).status_code==422

def test_invalid_model_combination_can_be_repaired_without_generation(tmp_path):
    class Planner:
        def __init__(self): self.calls=0
        def json_call(self,*args):
            self.calls+=1
            return dict(template_id='hero-image',skill_id='main-image',asset_type='primary',
                        copy_mode='exact' if self.calls==1 else 'none',copy_text='咖啡',
                        size='1024x1024',reason='展示商品'),None
    provider=Planner()
    with TestClient(create_app(data_dir=tmp_path,settings=Settings(vision_key='test'),provider_factory=lambda:provider)) as client:
        response=client.post('/api/handoffs',json={'brief':'帮我生成咖啡的淘宝电商图'})
        assert response.status_code==200
        draft=client.get('/api/handoffs/'+response.json()['id']).json()
        assert draft['copy_mode']=='none'
        assert client.get('/api/jobs').json()['items']==[]
