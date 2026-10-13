import pytest
from test_agent_api import build_client, create_conversation, FakeGateway
from app.services.image25_chat import requested

@pytest.mark.parametrize('text', ['我看看我在创作台做了什么图片', '查看之前生成的图片', '我做的图在哪里', '生成的图片好了没有'])
def test_history_is_not_generation(text):
    assert not requested(text)

@pytest.mark.parametrize('text', ['生成一张商品图', '帮我做一张海报', '重新生成这张图片'])
def test_explicit_generation_still_routes(text):
    assert requested(text)

def test_studio_navigation_and_history_do_not_invoke_model(tmp_path):
    with build_client(tmp_path, FakeGateway()) as client:
        cid = create_conversation(client)
        for text in ['前往电商工作台', '我看看我在创作台做了什么图片']:
            result = client.post(f'/api/conversations/{cid}/agent/messages', json={'content':text,'model_mode':'manual-glm'})
            assert result.status_code == 200
            assert result.json()['client_action']['path'] == '/creative-studio'
            assert 'ecommerce_job_id' not in result.json()['assistant']['content']
