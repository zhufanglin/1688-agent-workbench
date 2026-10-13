from fastapi.testclient import TestClient
from studio.api import create_app
from studio.config import Settings

def test_copy_draft_never_creates_image_job(tmp_path):
    class Provider:
        def json_call(self,prompt,images):
            assert images==[]
            return {'text':'让日常多一点心意'},{}
    with TestClient(create_app(data_dir=tmp_path,settings=Settings(vision_key='fake'),provider_factory=Provider)) as client:
        result=client.post('/api/copy/draft',json={'brief':'水杯海报，亲切自然'})
        assert result.status_code==200
        assert result.json()['text']=='让日常多一点心意'
        assert client.get('/api/jobs').json()['items']==[]
