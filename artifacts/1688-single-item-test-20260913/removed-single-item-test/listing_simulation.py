"""Local storage roundtrip only. No browser, credentials, or network executor."""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SimulationInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_id: str=Field(min_length=1,max_length=100)
    title: str=Field(min_length=1,max_length=60)
    draft_id: str=Field(min_length=1,max_length=100)
    mode: Literal['simulation']='simulation'

    @field_validator('title','draft_id','request_id')
    @classmethod
    def nonblank(cls,value):
        if not value.strip():raise ValueError('内容不能为空')
        return value


def fixture():
    root=Path(__file__).resolve().parents[3]/'artifacts/1688-single-item-test-20260913'
    product=json.loads((root/'product.json').read_text(encoding='utf-8'))
    binding=json.loads((root/'platform-binding.json').read_text(encoding='utf-8'))
    original=root/'product-original.jpg'
    return {'product':product,'draft_id':binding.get('draft',{}).get('id',''),
            'material_verified':hashlib.sha256(original.read_bytes()).hexdigest()==product['media'][0]['sha256'],
            'mode':'simulation','browser_connected':False,'platform_verified':False,
            'notice':'仅核对本地资料与存储读回；不会打开或修改1688草稿。'}


class SimulationStore:
    def __init__(self,root):
        root=Path(root);root.mkdir(parents=True,exist_ok=True);self.db=root/'listing-simulation.sqlite3'
        with sqlite3.connect(self.db) as c:
            c.execute('CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,owner TEXT,request_id TEXT,payload TEXT,result TEXT,UNIQUE(owner,request_id))')
            c.execute('CREATE TABLE IF NOT EXISTS forms(run_id TEXT PRIMARY KEY,title TEXT,draft_id TEXT)')

    def latest(self,owner):
        with sqlite3.connect(self.db) as c:
            row=c.execute('SELECT result FROM runs WHERE owner=? ORDER BY rowid DESC LIMIT 1',(owner,)).fetchone()
        return json.loads(row[0]) if row else None

    def run(self,owner,payload):
        data=payload.model_dump_json();ident=str(uuid4())
        with sqlite3.connect(self.db) as c:
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('SELECT payload,result FROM runs WHERE owner=? AND request_id=?',(owner,payload.request_id)).fetchone()
            if old:
                if old[0]!=data:raise ValueError('同一请求编号不能提交不同内容')
                return json.loads(old[1])
            # Persist into a separate local form record, then read through a new connection.
            c.execute('INSERT INTO forms VALUES(?,?,?)',(ident,payload.title,payload.draft_id))
            row=c.execute('SELECT title,draft_id FROM forms WHERE run_id=?',(ident,)).fetchone()
            result={'id':ident,'mode':'simulation','status':'SIMULATION_PASSED' if row==(payload.title,payload.draft_id) else 'SIMULATION_FAILED',
                    'created_at':datetime.now(timezone.utc).isoformat(),'draft_id':payload.draft_id,
                    'readback_title':row[0],'browser_executed':False,'platform_saved':False,'published':False,
                    'steps':[{'label':'接收测试标题与草稿编号','status':'passed'},
                             {'label':'写入本地模拟表单','status':'passed'},
                             {'label':'读取本地记录并核对','status':'passed' if row==(payload.title,payload.draft_id) else 'failed'},
                             {'label':'真实浏览器填写与保存','status':'blocked'}],
                    'message':'本地模拟通过；真实1688浏览器未连接，未保存或发布平台商品。'}
            c.execute('INSERT INTO runs VALUES(?,?,?,?,?)',(ident,owner,payload.request_id,data,json.dumps(result,ensure_ascii=False)))
        with sqlite3.connect(self.db) as reader:
            row=reader.execute('SELECT title,draft_id FROM forms WHERE run_id=?',(ident,)).fetchone()
            if row!=(payload.title,payload.draft_id):raise ValueError('本地提交后读回不一致')
        return result
