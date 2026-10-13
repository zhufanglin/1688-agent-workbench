from test_agent_api import build_client, create_conversation, FakeGateway
from app.services.assistant_tools import execute_read_command
from app.domain.models import User, Task, Conversation
from app.domain.enums import TaskStatus


def test_queries_are_owner_scoped_and_navigation_does_not_change_task(tmp_path):
    with build_client(tmp_path, FakeGateway()) as client:
        conversation = create_conversation(client)
        with client.app.state.session_factory() as session:
            owner = session.get(Conversation, conversation).user_id
            session.add(User(id='other-owner', display_name='Other'))
            session.flush()
            mine = Task(user_id=owner, conversation_id=conversation, title='自己的任务', status=TaskStatus.WAITING_CONFIRMATION)
            session.add_all([mine, Task(user_id='other-owner', title='别人的秘密任务')])
            session.commit()
            result = execute_read_command(session, owner, '查看我的任务')
            assert '自己的任务' in result['text']
            assert '秘密' not in result['text']
            assert execute_read_command(session, owner, '不要跳转到素材库') is None
            assert execute_read_command(session, owner, '打开https://1688.com') is None
            assert execute_read_command(session, owner, '删除所有文件') is None
            execute_read_command(session, owner, '跳转到素材库')
            session.refresh(mine)
            assert mine.status == TaskStatus.WAITING_CONFIRMATION


def test_navigation_returns_allowlisted_action_without_model(tmp_path):
    with build_client(tmp_path, FakeGateway()) as client:
        conversation = create_conversation(client)
        response = client.post(f'/api/conversations/{conversation}/agent/messages', json={
            'content': '跳转到素材库', 'model_mode': 'manual-glm'})
        assert response.status_code == 200
        assert response.json()['client_action'] == {'type': 'navigate', 'path': '/files'}


def test_read_tasks_uses_real_empty_database(tmp_path):
    with build_client(tmp_path, FakeGateway()) as client:
        conversation = create_conversation(client)
        response = client.post(f'/api/conversations/{conversation}/agent/messages', json={
            'content': '查看我的任务', 'model_mode': 'manual-glm'})
        assert response.status_code == 200
        assert '暂无任务' in response.json()['assistant']['content']['text']


def test_context_is_separate_from_visible_message(tmp_path):
    with build_client(tmp_path, FakeGateway()) as client:
        conversation = create_conversation(client)
        response = client.post(f'/api/conversations/{conversation}/agent/messages', json={
            'content': '我在哪个页面', 'model_mode': 'manual-glm', 'page_path': '/listing'})
        assert response.status_code == 200
        assert response.json()['user']['content']['text'] == '我在哪个页面'
        assert '商品与上架' in response.json()['assistant']['content']['text']
