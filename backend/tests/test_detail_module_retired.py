import pytest
from test_template_library import setup, payload
from app.domain.models import Task


@pytest.mark.parametrize('method,path',[
    ('GET','/api/detail-pages'),('POST','/api/detail-pages'),
    ('GET','/api/detail-pages/old'),('PATCH','/api/detail-pages/old'),
    ('POST','/api/detail-pages/old/generate-all'),
    ('POST','/api/detail-pages/old/modules/0/prepare'),
    ('POST','/api/detail-pages/old/approve-hero'),
    ('POST','/api/detail-pages/old/export'),
])
def test_retired_detail_api_is_not_available(setup,method,path):
    client,calls,file,app=setup
    # The SPA GET fallback yields 404; unsupported verbs yield 405.
    assert client.request(method,path,json={}).status_code in {404,405}
    assert not any(path.startswith('/api/detail-pages') for path in client.get('/openapi.json').json()['paths'])
    assert not calls


def test_chat_cannot_recreate_removed_split_page(setup):
    client,calls,file,app=setup
    cid=client.post('/api/conversations',json={'title':'旧入口','model_mode':'manual-glm'}).json()['id']
    response=client.post(f'/api/conversations/{cid}/agent/messages',json={
        'content':'做分屏详情长图，商品名称：测试杯','model_mode':'manual-glm','file_ids':[file['id']]})
    assert response.status_code==200
    answer=response.json()['assistant']['content']
    assert '已移除' in answer['text'] and not answer.get('detail_page_id')
    assert not answer.get('native_job_id') and not calls


def test_old_child_cannot_run_but_record_and_files_remain_readable(setup):
    client,calls,file,app=setup
    job=client.post('/api/template-jobs',json=payload(file)).json()
    with app.state.session_factory() as session:
        task=session.get(Task,job['id'])
        task.input_json={**task.input_json,'template':{**task.input_json['template'],'detail_page_id':'retired-page'}}
        session.commit()
    response=client.post(f"/api/template-jobs/{job['id']}/run")
    assert response.status_code==410
    assert client.get(f"/api/template-jobs/{job['id']}").status_code==200
    assert client.get(f"/api/files/{file['id']}/content").status_code==200
    assert not calls
