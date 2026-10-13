from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
from app.domain.models import Conversation, Message, User
from app.domain.enums import MessageRole, ModelMode

def test_delete_message_owned_only_and_preserve_conversation(tmp_path):
    app=create_app(Settings(database_url=f'sqlite:///{tmp_path}/test.db',storage_dir=tmp_path/'storage',session_required=False))
    with TestClient(app) as client:
        with app.state.session_factory() as s:
            s.add(User(id='other',display_name='other'));s.flush()
            own=Conversation(user_id='pilot',title='own',active_model_mode=ModelMode.MANUAL_GLM)
            other=Conversation(user_id='other',title='other',active_model_mode=ModelMode.MANUAL_GLM)
            s.add_all([own,other]);s.flush()
            message=Message(conversation_id=own.id,role=MessageRole.USER,content_json={'text':'test'})
            foreign=Message(conversation_id=other.id,role=MessageRole.ASSISTANT,content_json={'text':'private'})
            s.add_all([message,foreign]);s.flush();cid,mid,oid,fid=own.id,message.id,other.id,foreign.id;s.commit()
        assert client.delete(f'/api/conversations/{oid}/messages/{fid}').status_code==404
        assert client.delete(f'/api/conversations/{cid}/messages/{fid}').status_code==404
        assert client.delete(f'/api/conversations/{cid}/messages/{mid}').status_code==204
        assert client.get(f'/api/conversations/{cid}').json()['messages']==[]
        assert client.delete(f'/api/conversations/{cid}/messages/{mid}').status_code==404
