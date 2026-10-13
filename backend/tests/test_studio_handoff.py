from unittest.mock import patch
from test_agent_api import build_client,create_conversation,FakeGateway

def test_continue_white_background_keeps_missing_photo_not_copy(tmp_path):
    with build_client(tmp_path,FakeGateway()) as client:
        cid=create_conversation(client)
        for text in ['做一张白底商品图','做啊']:
            response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':text,'model_mode':'manual-glm'})
            assert response.status_code==200
            assert response.json()['assistant']['content']['type']=='studio_needs_product'
            assert response.json()['confirmation'] is None

def test_real_bridge_copies_picture_to_editable_studio_draft(tmp_path):
    import sys,io
    from pathlib import Path
    from PIL import Image
    from fastapi.testclient import TestClient
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'creative-studio'))
    from studio.api import create_app
    from studio.config import Settings
    studio=create_app(data_dir=tmp_path/'studio',settings=Settings())
    raw=io.BytesIO();Image.new('RGB',(8,8),'blue').save(raw,format='PNG')
    with build_client(tmp_path,FakeGateway()) as client:
        cid=create_conversation(client)
        upload=client.post('/api/files',files={'file':('product.png',raw.getvalue(),'image/png')})
        assert upload.status_code==201
        with patch('app.services.studio_handoff.httpx.Client',return_value=TestClient(studio)):
            response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'帮我做一张京东电商图','model_mode':'manual-glm','file_ids':[upload.json()['id']]})
        assert response.status_code==200
        ident=response.json()['client_action']['id']
    with TestClient(studio) as target:
        imported=target.get('/api/handoffs/'+ident).json()
        assert imported['brief']=='帮我做一张京东电商图'
        assert target.get(imported['references'][0]['url']).content==raw.getvalue()
        assert target.get('/api/jobs').json()['items']==[]

def test_image_request_uses_studio_not_legacy(tmp_path):
    with build_client(tmp_path,FakeGateway()) as client:
        cid=create_conversation(client)
        with patch('app.services.studio_handoff.transfer',return_value='a'*32):
            response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'前往电商工作台帮我做一张京东电商图','model_mode':'manual-glm'})
        assert response.status_code==200
        assert response.json()['client_action']=={'type':'studio_handoff','id':'a'*32}
        assert response.json()['assistant']['content']['type']=='studio_handoff'

def test_transfer_failure_does_not_fall_back_to_legacy(tmp_path):
    with build_client(tmp_path,FakeGateway()) as client:
        cid=create_conversation(client)
        with patch('app.services.studio_handoff.transfer',side_effect=RuntimeError('secret-provider-error')):
            response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'生成一张图片','model_mode':'manual-glm'})
        assert response.status_code==200
        text=response.json()['assistant']['content']['text']
        assert '未调用旧生图流程' in text
        assert 'secret' not in text
        assert 'client_action' not in response.json()

def test_white_request_waits_for_product_then_continues(tmp_path):
    import io
    from PIL import Image
    raw=io.BytesIO();Image.new('RGB',(8,8),'blue').save(raw,format='PNG')
    with build_client(tmp_path,FakeGateway()) as client:
        cid=create_conversation(client)
        with patch('app.services.studio_handoff.transfer') as transfer:
            first=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'帮我做小满coffee的白底图','model_mode':'manual-glm'})
            assert first.status_code==200 and 'client_action' not in first.json()
            assert first.json()['assistant']['content']['type']=='studio_needs_product'
            transfer.assert_not_called()
        image=client.post('/api/files',files={'file':('product.png',raw.getvalue(),'image/png')}).json()
        with patch('app.services.studio_handoff.transfer',return_value={'id':'b'*32,'planning':{'summary':'已选白底模板和主图技能。'}}) as transfer:
            next_turn=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'图片给你','model_mode':'manual-glm','file_ids':[image['id']]})
            assert next_turn.status_code==200
            assert next_turn.json()['client_action']['id']=='b'*32
            assert '小满coffee' in transfer.call_args.args[3]
            assert '已选白底模板' in next_turn.json()['assistant']['content']['text']
