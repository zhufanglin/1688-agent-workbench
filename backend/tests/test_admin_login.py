from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app


def test_admin_login_and_logout(tmp_path):
    settings = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'test.db'}", storage_dir=tmp_path / 'storage', frontend_dist_dir=tmp_path / 'dist', internal_access_token='legacy', safety_hash_secret='test-secret', login_username='admin', login_password='admin123', session_required=True)
    with TestClient(create_app(settings)) as client:
        assert client.get('/api/files').status_code == 401
        assert client.post('/api/session', json={'username':'admin','password':'wrong'}).status_code == 401
        assert client.post('/api/session', json={'access_token':'legacy'}).status_code == 401
        result = client.post('/api/session', json={'username':'admin','password':'admin123'})
        assert result.status_code == 200
        assert result.json()['user']['id'] == 'pilot'
        assert 'HttpOnly' in result.headers['set-cookie']
        assert client.get('/api/session').status_code == 200
        assert client.get('/api/files').status_code == 200
        assert client.delete('/api/session').status_code == 204
        assert client.get('/api/files').status_code == 401
        assert client.post('/api/session/browser-login', data={'username':'admin','password':'wrong'}).status_code == 401
        result = client.post('/api/session/browser-login', data={'username':'admin','password':'admin123'}, follow_redirects=False)
        assert result.status_code == 303
