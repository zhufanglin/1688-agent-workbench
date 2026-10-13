import pytest
from app.services.reply_grounding import grounded_chat, unsupported_execution_claim
from test_agent_api import FakeGateway, build_client, create_conversation, chat_intent, product_data_intent, product_data_output


@pytest.mark.parametrize('text', ['我已经把需求转交给设计师了。', '已生成18张主图并发送给你。', '我帮你联系设计师了', 'I have sent the images.', '已经整理好了并保存。', '图片已经生成好了。'])
def test_chat_rejects_unsupported_execution_claims(text):
    assert unsupported_execution_claim(text)
    assert grounded_chat(text) != text


@pytest.mark.parametrize('text', ['你好，我在。', '请告诉我杯身颜色。', '可以先讨论主图的构图。', '如何生成图片？'])
def test_ordinary_chat_and_questions_remain_natural(text):
    assert grounded_chat(text) == text


def test_fabricated_chat_claim_is_not_persisted_as_the_reply(tmp_path):
    fabricated = '已经将图片发送给设计师了。'
    gateway = FakeGateway(chat_intent(), fabricated)
    with build_client(tmp_path, gateway) as client:
        conversation = create_conversation(client)
        result = client.post(f'/api/conversations/{conversation}/agent/messages', json={'content': '设计师收到了吗？', 'model_mode': 'manual-glm'})
        assert result.status_code == 200
        reply = result.json()['assistant']['content']
        assert reply['type'] == 'chat'
        assert fabricated not in reply['text']
        assert '没有对应的业务执行结果' in reply['text']
        assert client.get(f'/api/conversations/{conversation}').json()['messages'][-1]['content']['text'] == reply['text']


def test_summary_cannot_turn_product_data_into_external_publication(tmp_path):
    fabricated = '已将商品发布到1688并通知设计师。'
    gateway = FakeGateway(product_data_intent(), product_data_output(), fabricated)
    with build_client(tmp_path, gateway) as client:
        conversation = create_conversation(client)
        result = client.post(f'/api/conversations/{conversation}/agent/messages', json={'content': '整理保温杯资料', 'model_mode': 'manual-glm'})
        assert result.status_code == 200
        assert result.json()['task']['status'] == 'completed'
        assert fabricated not in result.json()['assistant']['content']['text']
        assert '结构化产出' in result.json()['assistant']['content']['text']
