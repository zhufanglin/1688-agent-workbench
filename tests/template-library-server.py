"""Isolated browser-test backend. Never reads project .env or calls a provider."""
import base64
from io import BytesIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from PIL import Image
from app.config import Settings
from app.main import create_app
import uvicorn

fixture = Image.new('RGB', (2048, 2048), '#dedad1')
buffer = BytesIO()
fixture.save(buffer, 'PNG')
image_bytes = buffer.getvalue()


def generate(**kwargs):
    time.sleep(1)
    return SimpleNamespace(id='OFFLINE-BROWSER-FIXTURE',data=[SimpleNamespace(b64_json=base64.b64encode(image_bytes).decode())],usage={'generated_images':1})


with tempfile.TemporaryDirectory(prefix='template-browser-') as directory:
    temp=Path(directory)
    settings=Settings(_env_file=None,database_url=f'sqlite:///{temp / "test.db"}',storage_dir=temp/'storage',frontend_dist_dir=ROOT/'dist',internal_access_token='offline-template-test',safety_hash_secret='offline-test-secret',ark_api_key=None)
    app=create_app(settings,image_client=SimpleNamespace(images=SimpleNamespace(generate=generate)))
    uvicorn.run(app,host='127.0.0.1',port=8133,log_level='warning')
