"""Offline browser acceptance server. No credentials and no provider network calls."""
import sys
import tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.api import create_app
from studio.config import Settings
from test_service import FakeProvider
import uvicorn

if __name__=='__main__':
    uvicorn.run(create_app(tempfile.mkdtemp(prefix='creative-studio-browser-'),Settings(image_key='offline',vision_key='offline'),FakeProvider),host='127.0.0.1',port=8143,access_log=False)
