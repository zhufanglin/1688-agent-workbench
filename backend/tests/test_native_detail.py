from test_template_library import setup


def test_chat_native_one_call_and_automatic_check(setup,monkeypatch):
    client,calls,file,app=setup
    checked=[]
    def review(source,copy):
        checked.append(copy)
        return {'status':'needs_review','packaging_status':'unverified'}
    monkeypatch.setattr('app.services.native_campaign.inspect_copy',review)
    cid=client.post('/api/conversations',json={'title':'原生长图','model_mode':'manual-glm'}).json()['id']
    response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'做一个京东电商商品图\n商品名称：真实茶饮\n卖点：透明瓶身','model_mode':'manual-glm','file_ids':[file['id']]})
    assert response.status_code==200,response.text
    content=response.json()['assistant']['content']
    assert content['type']=='native_detail'
    job=client.get('/api/template-jobs/'+content['native_job_id']).json()
    assert not calls
    confirmation=job['confirmation']
    response=client.post(f"/api/confirmations/{confirmation['id']}/approve",json={'version':confirmation['version'],'idempotency_key':'native-test-approval'})
    assert response.status_code==200,response.text
    url='/api/template-jobs/'+job['id']+'/run'
    assert client.post(url).status_code==202
    assert len(calls)==1 and len(checked)==1
    assert checked[0][0]=='真实茶饮'
    assert client.get('/api/template-jobs/'+job['id']).json()['images'][0]['text_quality']['status']=='needs_review'
    assert client.post(url).status_code==202
    assert len(calls)==1
