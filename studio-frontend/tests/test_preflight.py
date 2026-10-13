from test_service import client, prepare, FakeProvider

def test_no_text_requirement_conflicts_before_any_model_call(client):
    response=prepare(client,brief='不要添加文字，只展示商品',copy_mode='exact',copy_text='新品上市')
    assert response.status_code==422
    assert '制作要求' in response.json()['detail']
    assert '画面文案' in response.json()['detail']
    assert client.get('/api/jobs').json()['items']==[]
    assert FakeProvider.calls==[]

def test_production_instructions_in_copy_explain_location_and_remedy(client):
    response=prepare(client,copy_mode='exact',copy_text='主标题：温馨生活\n副标题：采用温暖自然光拍摄，严格保留商品原生色彩')
    assert response.status_code==422
    assert '第2行' in response.json()['detail']
    assert '移到制作要求' in response.json()['detail']
    assert FakeProvider.calls==[]

def test_ordinary_labeled_marketing_copy_is_allowed(client):
    response=prepare(client,copy_mode='exact',copy_text='主标题：温馨生活\n副标题：陪伴每一天')
    assert response.status_code==200
