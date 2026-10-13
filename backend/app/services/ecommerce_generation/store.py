import base64
import binascii
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from uuid import UUID, uuid4


class Conflict(ValueError):pass


class InvalidCursor(ValueError):pass


def _encode_cursor(created_at, ident):
    raw=json.dumps([created_at,ident],separators=(',',':')).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def _decode_cursor(cursor):
    try:
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,512}',cursor):raise InvalidCursor('invalid cursor encoding')
        raw=base64.b64decode(cursor+'='*((4-len(cursor)%4)%4),altchars=b'-_',validate=True)
        value=json.loads(raw)
        if not isinstance(value,list) or len(value)!=2:raise InvalidCursor('invalid cursor shape')
        created_at,ident=value
        if type(created_at) is not str or not 20<=len(created_at)<=64:raise InvalidCursor('invalid cursor timestamp')
        parsed=datetime.fromisoformat(created_at)
        if parsed.tzinfo is None:raise InvalidCursor('invalid cursor timestamp')
        if type(ident) is not str or str(UUID(ident))!=ident:raise InvalidCursor('invalid cursor id')
        return created_at,ident
    except (binascii.Error,UnicodeDecodeError,json.JSONDecodeError,ValueError,TypeError) as exc:
        if isinstance(exc,InvalidCursor):raise
        raise InvalidCursor('invalid cursor') from exc


class JobStore:
    def __init__(self,root):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        self.db=self.root/'jobs.sqlite3'
        with self.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, owner TEXT NOT NULL, request_key TEXT NOT NULL, fingerprint TEXT NOT NULL, body TEXT NOT NULL, UNIQUE(owner,request_key))')

    def connect(self):return sqlite3.connect(self.db,timeout=30)

    def create(self,owner,payload,*,approval=None):
        # Internal engine fixtures may create queued work. HTTP always supplies approval.
        fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT fingerprint,body FROM jobs WHERE owner=? AND request_key=?',(owner,payload['request_id'])).fetchone()
            if row:
                if row[0]!=fingerprint:raise Conflict('request_id 已用于不同请求')
                return json.loads(row[1]),False
            job={'id':str(uuid4()),'owner':owner,'request':payload,'status':'queued','created_at':datetime.now(timezone.utc).isoformat(),
                 'attempts':[],'selected':None,'error':None,'automatic_retries':0}
            if approval is not None:job.update(status='waiting_confirmation',approval=approval)
            c.execute('INSERT INTO jobs VALUES(?,?,?,?,?)',(job['id'],owner,payload['request_id'],fingerprint,json.dumps(job,ensure_ascii=False)))
        return job,True

    def get(self,ident,owner=None):
        with self.connect() as c:
            row=c.execute('SELECT body FROM jobs WHERE id=?'+(' AND owner=?' if owner is not None else ''),(ident,owner) if owner is not None else (ident,)).fetchone()
        return json.loads(row[0]) if row else None

    def by_request(self,owner,request_id):
        with self.connect() as c:
            row=c.execute('SELECT body FROM jobs WHERE owner=? AND request_key=?',(owner,request_id)).fetchone()
        return json.loads(row[0]) if row else None

    def list_for_owner(self,owner,limit,cursor=None):
        parameters=[owner]
        boundary=''
        if cursor is not None:
            created_at,ident=_decode_cursor(cursor)
            boundary=" AND (json_extract(body,'$.created_at')<? OR (json_extract(body,'$.created_at')=? AND id<?))"
            parameters.extend((created_at,created_at,ident))
        parameters.append(limit+1)
        with self.connect() as c:
            rows=c.execute(
                "SELECT body FROM jobs WHERE owner=?"+boundary+
                " ORDER BY json_extract(body,'$.created_at') DESC,id DESC LIMIT ?",
                parameters,
            ).fetchall()
        jobs=[json.loads(row[0]) for row in rows]
        has_more=len(jobs)>limit
        jobs=jobs[:limit]
        next_cursor=_encode_cursor(jobs[-1]['created_at'],jobs[-1]['id']) if has_more else None
        return jobs,next_cursor

    def source_jobs_for_owner(self,owner,batch_size=250):
        last_rowid=0
        while True:
            with self.connect() as c:
                rows=c.execute(
                    'SELECT rowid,body FROM jobs WHERE owner=? AND rowid>? ORDER BY rowid LIMIT ?',
                    (owner,last_rowid,batch_size),
                ).fetchall()
            if not rows:return
            for _,body in rows:yield json.loads(body)
            last_rowid=rows[-1][0]
            if len(rows)<batch_size:return

    def decide(self,ident,owner,transition):
        """Serialize validation, source snapshot and first decision in one transaction."""
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT body FROM jobs WHERE id=? AND owner=?',(ident,owner)).fetchone()
            if not row:return None,False
            body=json.loads(row[0]);changed=transition(body)
            if changed:
                body['updated_at']=datetime.now(timezone.utc).isoformat()
                c.execute('UPDATE jobs SET body=? WHERE id=?',(json.dumps(body,ensure_ascii=False),ident))
        return body,changed

    def update(self,ident,**values):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE');row=c.execute('SELECT body FROM jobs WHERE id=?',(ident,)).fetchone()
            if not row:raise LookupError('job not found')
            body=json.loads(row[0]);body.update(values);body['updated_at']=datetime.now(timezone.utc).isoformat()
            c.execute('UPDATE jobs SET body=? WHERE id=?',(json.dumps(body,ensure_ascii=False),ident))
        return body

    def claim(self,ident):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE');row=c.execute('SELECT body FROM jobs WHERE id=?',(ident,)).fetchone()
            if not row:return False
            body=json.loads(row[0])
            if body['status']!='queued':return False
            body['status']='planning';c.execute('UPDATE jobs SET body=? WHERE id=?',(json.dumps(body,ensure_ascii=False),ident))
        return True

    def recover(self):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            for ident,raw in c.execute('SELECT id,body FROM jobs').fetchall():
                body=json.loads(raw)
                if body['status'] in {'queued','planning','generating','reviewing','correcting'}:
                    body.update(status='interrupted',error='服务中断，未自动重放付费请求。')
                    c.execute('UPDATE jobs SET body=? WHERE id=?',(json.dumps(body,ensure_ascii=False),ident))

    def directory(self,ident):
        # Only server-created UUIDs, never a client filesystem path.
        ident=str(UUID(ident));p=self.root/ident;p.mkdir(exist_ok=True);return p
