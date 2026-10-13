import hashlib
import io
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from PIL import Image

# 并入工作台后的改动：这个应用现在挂在 `/studio` 下，不能再用根路径的
# `/api/files/{id}`。前缀在挂载处设置（main.py），**读回时统一覆盖** ——
# 记录里存的是写入当时的 url，光改写入端会让老记录一直是错的。
API_PREFIX = ''



def now():return datetime.now(timezone.utc).isoformat()
def encode(data):return json.dumps(data,ensure_ascii=False,sort_keys=True)
class Conflict(ValueError):pass


class Store:
    def __init__(self,root):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        (self.root/'files').mkdir(exist_ok=True);(self.root/'jobs').mkdir(exist_ok=True)
        self.db=self.root/'studio.sqlite3'
        with self.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,request_key TEXT UNIQUE,hash TEXT,body TEXT NOT NULL)')

    def connect(self):return sqlite3.connect(self.db,timeout=30)

    def add_file(self,raw,name,kind='upload'):
        with Image.open(io.BytesIO(raw)) as im:
            width,height=im.size;fmt=im.format
            if width*height>50_000_000:raise ValueError('图片像素过大')
            im.verify()
        suffix={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp'}.get(fmt)
        if suffix is None:raise ValueError('仅支持JPG、PNG、WebP')
        ident=uuid4().hex;path=self.root/'files'/(ident+suffix);path.write_bytes(raw)
        data=dict(id=ident,name=Path(name).name[:150],kind=kind,width=width,height=height,suffix=suffix,sha256=hashlib.sha256(raw).hexdigest(),url=f'{API_PREFIX}/api/files/{ident}',created_at=now())
        with self.connect() as c:c.execute('INSERT INTO files VALUES(?,?)',(ident,encode(data)))
        return data

    def file(self,ident):
        with self.connect() as c:row=c.execute('SELECT body FROM files WHERE id=?',(ident,)).fetchone()
        if not row:return None
        data=json.loads(row[0])
        # 读回时按**当前**前缀重算：记录里那个 url 是写入当时算的，
        # 换了挂载前缀（或从独立部署搬进来）之后它就过期了。
        data['url']=f"{API_PREFIX}/api/files/{data['id']}"
        return data

    def file_path(self,ident):
        f=self.file(ident)
        if not f:raise ValueError('参考文件不存在')
        return self.root/'files'/(f['id']+f['suffix'])

    def get(self,ident,include_deleted=False):
        with self.connect() as c:row=c.execute("SELECT body FROM jobs WHERE id=? AND (? OR json_extract(body,'$.deleted_at') IS NULL)",(ident,include_deleted)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self):
        return self.page()['items']

    def page(self,limit=40,cursor=None,request_id=None):
        with self.connect() as c:
            if request_id:
                rows=c.execute("SELECT rowid,body FROM jobs WHERE request_key=? AND json_extract(body,'$.deleted_at') IS NULL",(request_id,)).fetchall()
            else:
                rows=c.execute("SELECT rowid,body FROM jobs WHERE rowid < ? AND json_extract(body,'$.deleted_at') IS NULL ORDER BY rowid DESC LIMIT ?", (cursor or 9223372036854775807,limit+1)).fetchall()
        return dict(items=[json.loads(r[1]) for r in rows[:limit]],next_cursor=rows[limit-1][0] if len(rows)>limit else None)

    def create(self,payload,compiled,config_revision):
        fingerprint=hashlib.sha256(encode(payload).encode()).hexdigest()
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT hash,body FROM jobs WHERE request_key=?',(payload['request_id'],)).fetchone()
            if row:
                if json.loads(row[1]).get('deleted_at'):raise Conflict('该创作记录已删除，请新建创作')
                if row[0]!=fingerprint:raise Conflict('这次请求已用于其他需求，请重新准备')
                return json.loads(row[1])
            job=dict(id=uuid4().hex,request=payload,compiled=compiled,config_revision=config_revision,revision=1,status='awaiting_approval',created_at=now(),updated_at=now(),outputs=[],accepted_output_id=None,error=None,usage=[],plan=None)
            c.execute('INSERT INTO jobs VALUES(?,?,?,?)',(job['id'],payload['request_id'],fingerprint,encode(job)))
            return job

    def change(self,ident,transform):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE');row=c.execute('SELECT body FROM jobs WHERE id=?',(ident,)).fetchone()
            if not row:raise ValueError('任务不存在')
            job=json.loads(row[0]);
            if job.get('deleted_at'):raise Conflict('该创作记录已删除')
            transform(job);job['revision']+=1;job['updated_at']=now()
            c.execute('UPDATE jobs SET body=? WHERE id=?',(encode(job),ident));return job

    def update(self,ident,**fields):return self.change(ident,lambda job:job.update(fields))

    def claim(self,ident,revision,config_revision):
        def transform(j):
            if j['revision']!=revision or j['status']!='awaiting_approval':raise Conflict('任务版本已变化，未重复生成')
            if j['config_revision']!=config_revision:raise Conflict('模型配置已变化，请重新准备')
            j.update(status='queued',approved_at=now())
        return self.change(ident,transform)

    def accept(self,ident,revision,output):
        def transform(j):
            if j['revision']!=revision:raise Conflict('任务版本已变化，请刷新后操作')
            if output not in {o['id'] for o in j['outputs']}:raise ValueError('不是本任务的结果')
            j['accepted_output_id']=output
        return self.change(ident,transform)

    def delete(self,ident):
        def transform(job):
            if job['status'] in ('queued','planning','generating','reviewing','correcting'):
                raise Conflict('任务正在生成，请完成后再删除')
            job['deleted_at']=now()
        self.change(ident,transform)

    def recover(self):
        with self.connect() as c:
            rows=c.execute("SELECT body FROM jobs WHERE json_extract(body,'$.status') IN ('queued','planning','generating','reviewing','correcting')").fetchall()
        for j in [json.loads(r[0]) for r in rows]:
            if j['status'] in ('queued','planning','generating','reviewing','correcting'):
                self.update(j['id'],status='needs_review' if j['outputs'] else 'failed_or_uncertain',error='服务中断，已有结果保留。未自动重新提交，请核对供应商记录。')
