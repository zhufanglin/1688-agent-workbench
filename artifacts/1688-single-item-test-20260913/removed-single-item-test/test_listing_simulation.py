import pytest
from app.services.listing_simulation import SimulationStore, SimulationInput


def test_roundtrip_is_persisted_and_replay_is_idempotent(tmp_path):
    store=SimulationStore(tmp_path)
    payload=SimulationInput(request_id='test-1',title='测试标题',draft_id='draft-1')
    result=store.run('alice',payload)
    assert result['status']=='SIMULATION_PASSED'
    assert result['browser_executed'] is False and result['platform_saved'] is False
    assert result['readback_title']=='测试标题'
    assert SimulationStore(tmp_path).run('alice',payload)['id']==result['id']
    assert store.latest('bob') is None
    assert store.latest('alice')['id']==result['id']
    with pytest.raises(ValueError):store.run('alice',payload.model_copy(update={'title':'不同标题'}))


def test_live_mode_is_not_an_available_execution_path(tmp_path):
    with pytest.raises(ValueError):SimulationInput(request_id='one',title='测试',draft_id='one',mode='live')
    with pytest.raises(ValueError):SimulationInput(request_id='one',title=' ',draft_id='one')


def test_http_fixture_run_restore_and_live_rejection(tmp_path):
    from fastapi.testclient import TestClient
    from test_listing_offline_http import build_app
    with TestClient(build_app(tmp_path)) as client:
        url='/api/listing-offline/single-item-test'
        data=client.get(url).json()
        assert data['material_verified'] and not data['browser_connected']
        payload={'request_id':'api-test','title':data['product']['title'],'draft_id':data['draft_id']}
        response=client.post(url,json=payload)
        assert response.status_code==200
        assert client.get(url).json()['latest']['id']==response.json()['id']
        assert client.post(url,json={**payload,'mode':'live'}).status_code==422
