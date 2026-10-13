from test_agent_api import FakeGateway, build_client, create_conversation, product_data_intent, product_data_output, asset_plan_output


def test_missing_and_deleted_attachment_rejected_before_model_call(tmp_path):
    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation = create_conversation(client)
        uploaded = client.post('/api/files', files={'file': ('cup.png', b'\x89PNG\r\n\x1a\ntest', 'image/png')}).json()
        client.delete(f"/api/files/{uploaded['id']}")
        for file_id in ('not-a-file', uploaded['id']):
            response = client.post(f'/api/conversations/{conversation}/agent/messages', json={
                'content': '生成主图', 'model_mode': 'manual-glm', 'file_ids': [file_id],
            })
            assert response.status_code == 422
        assert gateway.requests == []
        assert client.get(f'/api/conversations/{conversation}').json()['messages'] == []


def test_multiple_products_require_explicit_source_before_paid_call(tmp_path):
    first = product_data_intent()
    first['entities'] = {'商品名称': '水杯', '容量': '500ml'}
    second = product_data_intent()
    second['entities'] = {'商品名称': '饭盒', '容量': '1000ml'}
    gateway = FakeGateway(first, product_data_output(), '已整理水杯', second, product_data_output(), '已整理饭盒',
        {'scenario': 'manufacturing', 'goal': '生成主图', 'entities': {}, 'missing_fields': [], 'suggested_skill': 'product_asset_workflow'},
        product_data_output(), asset_plan_output())
    with build_client(tmp_path, gateway) as client:
        conversation = create_conversation(client)
        created = []
        for content in ('整理水杯资料', '整理饭盒资料'):
            response = client.post(f'/api/conversations/{conversation}/agent/messages', json={'content': content, 'model_mode': 'manual-glm'})
            assert response.status_code == 200
            created.append(response.json()['task']['id'])
        payload = {'content': '给这个商品生成主图', 'model_mode': 'manual-glm'}
        question = client.post(f'/api/conversations/{conversation}/agent/messages', json=payload)
        assert question.status_code == 409
        assert question.json()['error']['code'] == 'product_source_required'
        assert {item['id'] for item in question.json()['error']['details']['candidates']} == set(created)
        assert len(gateway.requests) == 6
        other = create_conversation(client)
        invalid = client.post(f'/api/conversations/{other}/agent/messages', json={**payload, 'source_task_id': created[0]})
        assert invalid.status_code == 422
        assert len(gateway.requests) == 6
        resolved = client.post(f'/api/conversations/{conversation}/agent/messages', json={**payload, 'source_task_id': created[0]})
        assert resolved.status_code == 200
        assert resolved.json()['task']['status'] == 'waiting_confirmation'
        detail = client.get(f"/api/tasks/{resolved.json()['task']['id']}").json()
        assert detail['input']['inherited_product_context']['task_id'] == created[0]
        assert detail['input']['agent_state']['entities']['容量'] == '500ml'


def test_attachment_can_be_added_while_collecting_product_information(tmp_path):
    import json
    incomplete = product_data_output()
    incomplete['missing_fields'] = ['颜色']
    gateway = FakeGateway(product_data_intent(), incomplete, {'intent':'provide_information','reply':'收到','values':{'颜色':'黑色'}}, '补充完成')
    with build_client(tmp_path, gateway) as client:
        conversation = create_conversation(client)
        first = client.post(f'/api/conversations/{conversation}/agent/messages', json={'content': '整理水杯资料', 'model_mode': 'manual-glm'})
        assert first.json()['confirmation']['action_type'] == 'provide_information'
        uploaded = client.post('/api/files', files={'file': ('cup.png', b'\x89PNG\r\n\x1a\ntest', 'image/png')}).json()
        response = client.post(f'/api/conversations/{conversation}/agent/messages', json={
            'content': '颜色为黑色，附上参考图', 'model_mode': 'manual-glm', 'file_ids': [uploaded['id']],
        })
        assert response.status_code == 200
        assert response.json()['task']['status'] == 'completed'
        detail=client.get('/api/tasks/'+response.json()['task']['id']).json()
        assert detail['input']['agent_state']['entities']['file_ids'] == [uploaded['id']]
        assert detail['output']['attributes']['color'] == '黑色'


def test_other_users_attachment_is_rejected_before_paid_call(tmp_path):
    from app.domain.models import StoredFile, User
    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation = create_conversation(client)
        uploaded = client.post('/api/files', files={'file': ('private.png', b'\x89PNG\r\n\x1a\nprivate', 'image/png')}).json()
        with client.app.state.session_factory() as session:
            session.add(User(id='other', display_name='Other'))
            session.flush()
            session.get(StoredFile, uploaded['id']).user_id = 'other'
            session.commit()
        response = client.post(f'/api/conversations/{conversation}/agent/messages', json={
            'content': '生成主图', 'model_mode': 'manual-glm', 'file_ids': [uploaded['id']],
        })
        assert response.status_code == 422
        assert gateway.requests == []
