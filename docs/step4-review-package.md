# Step4 review package

Files are untracked or pre-existing dirty work; no clean commit diff available. Current scoped source snapshot for review; frontend productPages integration passes optional conversationId and exposes image-task button independent of draft. No secrets included.

## 1688-agent-workbench/backend/app/api/ecommerce_jobs.py

from concurrent.futures import ThreadPoolExecutor
import os
from io import BytesIO
from hashlib import sha256
from datetime import datetime, timezone, timedelta
from PIL import Image
from fastapi import APIRouter, HTTPException, Request
from app.api.files import get_file_or_404
from app.domain.enums import FileStatus
from app.services.file_store import FileStore, FileStoreError
from app.services.ecommerce_generation.contracts import JobRequest, ApprovalRequest
from app.services.ecommerce_generation.store import JobStore, Conflict
from app.services.ecommerce_generation.provider import Providers
from app.services.ecommerce_generation.engine import Engine
from app.services.ecommerce_generation.preparation import Preparation, capabilities, prepare, configuration_revision
from app.api.conversations import get_conversation_or_404

router=APIRouter()


def initialize(app):
    app.state.ecommerce_store=JobStore(app.state.settings.storage_dir/'ecommerce-jobs')
    lock=(app.state.ecommerce_store.root/'service.lock').open('a+b')
    lock.seek(0)
    if not lock.read(1):lock.write(b'0');lock.flush()
    lock.seek(0)
    try:
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        lock.close();raise RuntimeError('同一storage_dir只能运行一个生图任务服务，请使用 --workers 1')
    app.state.ecommerce_lock=lock
    app.state.ecommerce_store.recover()
    app.state.ecommerce_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='ecommerce-job')


def shutdown(app):
    app.state.ecommerce_executor.shutdown(wait=True)
    lock=app.state.ecommerce_lock;lock.seek(0)
    if os.name=='nt':
        import msvcrt
        msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
    else:
        import fcntl
        fcntl.flock(lock.fileno(),fcntl.LOCK_UN)
    lock.close()


def configuration(settings):
    missing=[]
    if not settings.ecommerce_generation_enabled:missing.append('ECOMMERCE_GENERATION_ENABLED')
    if not settings.ecommerce_image_key:missing.append('ECOMMERCE_IMAGE_KEY')
    if not settings.ecommerce_vision_key:missing.append('ECOMMERCE_VISION_KEY')
    return {'ready':not missing,'missing':missing,'image_model':settings.ecommerce_image_model,
            'vision_model':settings.ecommerce_vision_model,'image_types':['main','detail','sku']}


def public(job):
    result={k:v for k,v in job.items() if k!='owner'}
    attempts=[]
    for item in job['attempts']:
        entry=dict(item);file_id=item['file_id']
        entry.update(preview_url=f'/api/files/{file_id}/content?inline=true',download_url=f'/api/files/{file_id}/content')
        attempts.append(entry)
    result['attempts']=attempts
    result['result']=attempts[job['selected']] if job['selected'] is not None else None
    result['notice']='completed 表示自动质检通过，不代表人工验收。needs_review 或失败时请检查候选结果。'
    return result


@router.get('/configuration')
def get_configuration(request:Request):return configuration(request.app.state.settings)


@router.get('/capabilities')
def get_capabilities(request: Request):
    return capabilities(request.app.state.settings)


@router.post('/prepare')
def prepare_image(payload: Preparation, request: Request):
    # Read-only against owned uploads; never construct Providers, a job or an executor task.
    with request.app.state.session_factory() as session:
        for ref in payload.references:
            item = get_file_or_404(session, ref.file_id, request.state.user_id)
            if item.status != FileStatus.READY:
                raise HTTPException(422, '参考图片尚不可用')
            if item.mime_type not in {'image/png', 'image/jpeg', 'image/webp'}:
                raise HTTPException(422, '参考文件必须是 PNG、JPEG 或 WebP 图片')
            try:
                path = FileStore(request.app.state.settings, session).resolve(item)
                with Image.open(path) as picture:
                    if picture.width * picture.height > 40_000_000:
                        raise ValueError('Image too large')
                    picture.verify()
                # JPEG verify() checks headers but may not decode truncated pixel data.
                with Image.open(path) as picture:
                    picture.load()
            except (FileStoreError, OSError, ValueError):
                raise HTTPException(422, '参考图片无法读取，请重新上传')
    return prepare(payload, request.app.state.settings)


def execute_job(app,ident,source,settings):
    provider=None
    try:
        provider=Providers(settings)
        def persist(path,owner):
            with app.state.session_factory() as session:
                suffix=path.suffix
                with Image.open(path) as im:mime=Image.MIME[im.format]
                item=FileStore(settings,session).save_generated(path.read_bytes(),user_id=owner,
                    original_name=f'ecommerce-{ident}-{path.parent.name}{suffix}',suffix=suffix,mime_type=mime)
                session.commit();return item.id
        Engine(app.state.ecommerce_store,provider,persist).run(ident,source)
    except Exception as e:
        app.state.ecommerce_store.update(ident,status='failed_or_uncertain',error=type(e).__name__)
    finally:
        if provider:provider.close()


def reference_bytes(app,settings,owner,file_id):
    with app.state.session_factory() as session:
        item=get_file_or_404(session,file_id,owner)
        if item.status!=FileStatus.READY:raise HTTPException(422,'商品图片尚不可用')
        if item.mime_type not in {'image/png','image/jpeg','image/webp'}:raise HTTPException(422,'仅支持商品图片')
        try:
            source=FileStore(settings,session).resolve(item)
            raw=source.read_bytes()
            with Image.open(BytesIO(raw)) as im:
                if im.width*im.height>40_000_000:raise ValueError('Image too large')
                im.verify()
            with Image.open(BytesIO(raw)) as im:im.load()
        except (FileStoreError,OSError,ValueError):raise HTTPException(422,'商品图片无法读取')
    return raw,source.suffix


@router.post('',status_code=202)
def create_job(payload:JobRequest,request:Request):
    app=request.app;settings=app.state.settings.model_copy(deep=True);owner=request.state.user_id
    # Recover an uncertain creation using the frozen request even after config/source drift.
    existing=app.state.ecommerce_store.by_request(owner,payload.request_id)
    if existing:
        if existing['request']!=payload.model_dump():raise HTTPException(409,'request_id 已被不同请求使用')
        return public(existing)
    cfg=configuration(settings)
    if not cfg['ready']:raise HTTPException(503,detail=cfg)
    revision=configuration_revision(settings)
    if payload.configuration_revision is not None and payload.configuration_revision!=revision:
        raise HTTPException(422,'执行配置已变化，请重新检查')
    if payload.conversation_id:
        with app.state.session_factory() as session:get_conversation_or_404(session,payload.conversation_id,owner)
    raw,_=reference_bytes(app,settings,owner,payload.reference_file_id)
    approval={'version':1,'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat(),
        'image_model':settings.ecommerce_image_model,'vision_model':settings.ecommerce_vision_model,
        'configuration_revision':revision,'size':payload.size,'reference_sha256':sha256(raw).hexdigest(),
        'max_image_calls':1+payload.max_iterations,'planning_calls':2,'max_review_calls':1+payload.max_iterations,
        'manual_acceptance_required':True,'actual_cost':None,
        'summary':f'首次生图1次，最多修正{payload.max_iterations}次；规划与文案复核共2次模型调用，每张候选自动审核1次。可能产生费用，自动质检不等于人工验收。'}
    try:job,_=app.state.ecommerce_store.create(owner,payload.model_dump(),approval=approval)
    except Conflict:raise HTTPException(409,'request_id 已被不同请求使用')
    return public(job)


def decide_job(ident,payload,request,approve):
    app=request.app;owner=request.state.user_id;settings=app.state.settings.model_copy(deep=True)
    snapshot=None
    def transition(job):
        nonlocal snapshot
        approval=job.get('approval')
        if not approval or payload.version!=approval['version']:raise HTTPException(409,'审批版本已变化')
        if approve and job.get('approved_at'):return False
        if not approve and job['status']=='rejected':return False
        if job['status']=='expired':return False
        if job['status']!='waiting_confirmation':raise HTTPException(409,'任务已处理，不能修改审批')
        if datetime.fromisoformat(approval['expires_at'])<=datetime.now(timezone.utc):
            job.update(status='expired');return True
        now=datetime.now(timezone.utc).isoformat()
        if not approve:
            job.update(status='rejected',rejected_by=owner,rejected_at=now);return True
        cfg=configuration(settings)
        if not cfg['ready']:raise HTTPException(503,detail=cfg)
        if configuration_revision(settings)!=approval['configuration_revision']:raise HTTPException(409,'执行配置已变化，请重新检查')
        try:raw,suffix=reference_bytes(app,settings,owner,job['request']['reference_file_id'])
        except HTTPException as exc:raise HTTPException(409,'商品图片已变化或不可用') from exc
        if sha256(raw).hexdigest()!=approval['reference_sha256']:raise HTTPException(409,'商品图片已变化，请创建新任务')
        snapshot=app.state.ecommerce_store.directory(ident)/('approved-source'+suffix)
        # Exclusive durable snapshot; uncertain writes never authorize replay.
        with snapshot.open('xb') as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        job.update(status='queued',approved_by=owner,approved_at=now)
        return True
    try:job,changed=app.state.ecommerce_store.decide(ident,owner,transition)
    except OSError:raise HTTPException(409,'审批快照无法安全保存，请创建新任务')
    if job is None:raise HTTPException(404,'任务不存在')
    if job['status']=='expired':raise HTTPException(410,'审批已过期，请创建新任务')
    if approve and changed:
        try:app.state.ecommerce_executor.submit(execute_job,app,ident,snapshot,settings)
        except Exception:
            app.state.ecommerce_store.update(ident,status='failed_or_uncertain',error='任务提交结果不确定，未自动重试')
        job=app.state.ecommerce_store.get(ident,owner)
    return public(job)


@router.post('/{ident}/approve')
def approve_job(ident:str,payload:ApprovalRequest,request:Request):return decide_job(ident,payload,request,True)


@router.post('/{ident}/reject')
def reject_job(ident:str,payload:ApprovalRequest,request:Request):return decide_job(ident,payload,request,False)


@router.get('/by-request/{request_id}')
def get_job_by_request(request_id:str,request:Request):
    job=request.app.state.ecommerce_store.by_request(request.state.user_id,request_id)
    if job is None:raise HTTPException(404,'任务不存在')
    return public(job)


@router.get('/{ident}')
def get_job(ident:str,request:Request):
    job=request.app.state.ecommerce_store.get(ident,request.state.user_id)
    if job is None:raise HTTPException(404,'任务不存在')
    return public(job)



## 1688-agent-workbench/backend/app/services/ecommerce_generation/contracts.py

from typing import Literal
import unicodedata
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')


class JobRequest(Strict):
    request_id: str=Field(min_length=1,max_length=100)
    reference_file_id: str=Field(min_length=1,max_length=100)
    brief: str=Field(min_length=1,max_length=3000)
    image_type: Literal['main','detail','sku']='detail'
    style: str=Field(default='auto',max_length=300)
    confirmed_facts: list[str]=Field(default_factory=list,max_length=20)
    sku_label: str | None=Field(default=None,max_length=80)
    max_iterations: int=Field(default=2,ge=0,le=4)
    size: str | None=Field(default=None,max_length=30)
    configuration_revision: str | None=Field(default=None,max_length=100)
    conversation_id: str | None=Field(default=None,min_length=1,max_length=100)

    @model_validator(mode='after')
    def validate_facts(self):
        expected='1440x3120' if self.image_type=='detail' else '1024x1024'
        if self.size is None:self.size=expected
        if self.size!=expected:raise ValueError('所选尺寸不支持此图片用途')
        if any(not s.strip() or len(s)>300 for s in self.confirmed_facts):raise ValueError('商品资料过长或为空')
        if self.image_type=='sku' and not (self.sku_label or '').strip():raise ValueError('SKU图需要已确认的规格名称 sku_label')
        return self


class ApprovalRequest(Strict):
    version: int=Field(strict=True,ge=1)


class Copy(Strict):
    id: str=Field(pattern=r'^[a-zA-Z0-9_-]{1,40}$')
    text: str=Field(min_length=1,max_length=80)
    role: Literal['title','body']='body'


class Plan(Strict):
    category: Literal['food','fashion','electronics','toy','accessory','home','other']
    identity: list[str]=Field(min_length=1,max_length=20)
    unknowns: list[str]=Field(default_factory=list,max_length=20)
    art_direction: str=Field(min_length=1,max_length=4000)
    copy: list[Copy]=Field(min_length=1,max_length=16)

    @model_validator(mode='after')
    def unique_copy(self):
        if len({x.id for x in self.copy})!=len(self.copy):raise ValueError('duplicate copy id')
        return self


class LocatedText(Strict):
    id: str
    box: tuple[float,float,float,float]
    observed: str=Field(max_length=200)
    legible: bool
    ocr_indices: list[int]=Field(default_factory=list,max_length=20)

    @model_validator(mode='after')
    def valid_box(self):
        a,b,c,d=self.box
        if not (0<=a<c<=1 and 0<=b<d<=1):raise ValueError('invalid normalized box')
        return self


class Review(Strict):
    product_status: Literal['consistent','mismatch','uncertain']
    layout_status: Literal['consistent','mismatch','uncertain']
    issues: list[str]=Field(max_length=20)
    text: list[LocatedText]=Field(min_length=1,max_length=16)


def canonical_review(data,rows,canvas):
    from copy import deepcopy
    from .regional_qa import bounds
    data=deepcopy(data);w,h=canvas
    for item in data.get('text',[]):
        indices=item.get('ocr_indices',[])
        if not isinstance(indices,list) or any(type(i) is not int or i<0 or i>=len(rows) for i in indices):
            raise ValueError('invalid OCR indices')
        if indices:
            boxes=[bounds(rows[i]) for i in indices]
            item['box']=[max(0,min(b[0] for b in boxes)/w),max(0,min(b[1] for b in boxes)/h),
                         min(1,max(b[2] for b in boxes)/w),min(1,max(b[3] for b in boxes)/h)]
    return Review.model_validate(data)


def norm(s):
    return ''.join(unicodedata.normalize('NFKC',s).split())


def quality(plan,review,rows,canvas):
    from .regional_qa import assess
    ids=[x.id for x in review.text]
    if len(ids)!=len(set(ids)) or set(ids)!={x.id for x in plan.copy}:raise ValueError('incomplete text localization')
    for i,a in enumerate(review.text):
        for b in review.text[i+1:]:
            if min(a.box[2],b.box[2])>max(a.box[0],b.box[0]) and min(a.box[3],b.box[3])>max(a.box[1],b.box[1]):
                raise ValueError('overlapping text localization')
    boxes={x.id:x for x in review.text};w,h=canvas
    manifest={'canvas':[w,h],'min_confidence':.9,'fields':[
        {'id':x.id,'expected':x.text,'kind':'overlay','rect':[v*(w if i%2==0 else h) for i,v in enumerate(boxes[x.id].box)]}
        for x in plan.copy]}
    if any(x.ocr_indices for x in review.text):
        used=set();fields=[]
        for spec in manifest['fields']:
            indices=boxes[spec['id']].ocr_indices
            if any(i<0 or i>=len(rows) or i in used for i in indices) or len(indices)!=len(set(indices)):
                raise ValueError('invalid or reused OCR row index')
            used.update(indices)
            selected=[rows[i] for i in indices]
            # Read the specific spatial lines assigned by vision, including wrapped lines.
            # No matching against an undifferentiated whole-page string.
            if selected:
                from .regional_qa import bounds
                bs=[bounds(r) for r in selected]
                spec={**spec,'rect':[min(b[0] for b in bs)-1,min(b[1] for b in bs)-1,max(b[2] for b in bs)+1,max(b[3] for b in bs)+1]}
            fields.extend(assess(selected,{'fields':[spec],'min_confidence':.9})['fields'])
        audit={'fields':fields,'matched_count':sum(f['status']=='matched' for f in fields),'field_count':len(fields),
               'unassigned_rows':[r for i,r in enumerate(rows) if i not in used],'visual_review_required':True,'scope':'Vision-assigned unique OCR line indices'}
    else:
        audit=assess(rows,manifest)
    matched=[x['id'] for x in audit['fields'] if x['status']=='matched' and boxes[x['id']].legible and norm(boxes[x['id']].observed)==norm(x['expected'])]
    # Unassigned OCR is never silently dismissed as decorative or packaging text.
    extra=[r['text'] for r in audit['unassigned_rows']]
    issues=review.issues+(['未分配文字：'+', '.join(extra)] if extra else [])
    passed=len(matched)==len(plan.copy) and review.product_status=='consistent' and review.layout_status=='consistent' and not issues
    return {**audit,'matched_ids':matched,'product_status':review.product_status,'layout_status':review.layout_status,
            'issues':issues,'passed':passed,'vision_review':review.model_dump(),
            'notice':'自动模型审核与OCR通过不等于真实商品百分百还原或人工验收。'}


def prefer(best,candidate):
    old=set(best['matched_ids']);new=set(candidate['matched_ids'])
    if old-new or candidate['product_status']!='consistent' or candidate['layout_status']!='consistent':return False
    if len(candidate['issues'])>len(best['issues']):return False
    return bool(new-old) or candidate['passed'] and not best['passed'] or (
        best['product_status']!='consistent' or best['layout_status']!='consistent')



## 1688-agent-workbench/backend/app/services/ecommerce_generation/store.py

import hashlib
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4


class Conflict(ValueError):pass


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
        from uuid import UUID
        ident=str(UUID(ident));p=self.root/ident;p.mkdir(exist_ok=True);return p



## 1688-agent-workbench/backend/app/services/ecommerce_generation/preparation.py

"""Non-executing migration contract. Engine presets are NOT provider certification."""
from hashlib import sha256
import json
from typing import Literal

from pydantic import Field
from .contracts import Strict


class Reference(Strict):
    file_id: str = Field(min_length=1, max_length=100)
    role: Literal['product', 'style', 'model']


class Preparation(Strict):
    brief: str = Field(default='', max_length=3000)
    image_type: Literal['main', 'detail', 'sku'] = 'main'
    size: str = Field(default='', max_length=30)
    model_id: str = Field(default='configured-default', min_length=1, max_length=100)
    references: list[Reference] = Field(default_factory=list, max_length=6)
    sku_label: str = Field(default='', max_length=80)
    confirmed_facts: list[str] = Field(default_factory=list, max_length=20)
    skill_id: str | None = Field(default=None, max_length=100)


def configuration_revision(settings):
    # Explicit allowlist: never hash or expose credentials. Bump protocol for code options.
    values={name:getattr(settings,name) for name in (
        'ecommerce_image_model','ecommerce_vision_model','ecommerce_image_base_url',
        'ecommerce_vision_base_url','ecommerce_generation_enabled')}
    values['execution_protocol']='ecommerce-approval-v1:retries=0:vision_tokens=6500:planning_calls=2:image_n=1:quality=high:output=png:vision_timeout=150:image_timeout=240'
    return sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()


def capabilities(settings):
    from app.services.visual_skill_profiles import PROFILE_RESOURCES
    model = settings.ecommerce_image_model
    # No credentials/URLs in the public contract. Revision is advisory, not an approval token.
    revision = configuration_revision(settings)
    return {
        'contract_version': 'image-preparation-v1',
        'model': {'id': 'configured-default', 'request_model': model,
                  'configuration_revision': revision, 'verification': 'unchecked'},
        'execution_ready': False,
        'approval_available': True,
        'types': {
            'main': {'label': '主图', 'sizes': ['1024x1024']},
            'detail': {'label': '详情长图', 'sizes': ['1440x3120']},
            'sku': {'label': 'SKU图', 'sizes': ['1024x1024']},
        },
        'reference_roles': ['product'],
        'max_product_references': 1,
        'skills': [{'id': name, 'legacy_status': 'design_profile',
                    'ecommerce_status': 'not_integrated'} for name in PROFILE_RESOURCES],
        'notice': '参数检查不生成图片。尺寸为现有引擎请求值，供应商能力仍待实测；创建任务后须人工批准才执行，自动质检不等于人工验收。',
    }


def prepare(payload, settings):
    catalog = capabilities(settings)
    issues = []
    def issue(field, code, message):
        issues.append({'field': field, 'code': code, 'message': message})
    if not payload.brief.strip():
        issue('brief', 'brief_required', '请描述这张图片的制作需求。')
    if payload.model_id != catalog['model']['id']:
        issue('model_id', 'model_unavailable', '该模型未登记，不能自动切换到其他模型。')
    if payload.size not in catalog['types'][payload.image_type]['sizes']:
        issue('size', 'unsupported_size', '当前引擎尚未接入此用途下的所选尺寸；原选择保留，不自动缩放。')
    products = [ref for ref in payload.references if ref.role == 'product']
    if not products:
        issue('references', 'product_required', '当前电商引擎需要一张商品原图；纯文生图尚未接通。')
    if len(products) > 1:
        issue('references', 'too_many_product_references', '当前引擎只接收一张商品原图，请明确选择。')
    if any(ref.role != 'product' for ref in payload.references):
        issue('references', 'unsupported_reference_role', '当前电商引擎未接入风格图或模特图；不会将它们当作商品图或静默丢弃。')
    if len({ref.file_id for ref in payload.references}) != len(payload.references):
        issue('references', 'duplicate_reference', '同一文件不能重复指定角色。')
    if payload.image_type == 'sku' and not payload.sku_label.strip():
        issue('sku_label', 'sku_label_required', '请填写用户已确认的 SKU 规格名称，不能推断规格。')
    if any(not fact.strip() or len(fact) > 300 for fact in payload.confirmed_facts):
        issue('confirmed_facts', 'invalid_facts', '每项已确认资料须为非空文字且不超过300字。')
    if payload.skill_id:
        issue('skill_id', 'skill_not_integrated', '此电商引擎尚未接入指定 Skill；不会假装已经使用。')
    return {'valid': not issues, 'execution_ready': False, 'issues': issues,
            'normalized': payload.model_dump(), 'model': catalog['model'],
            'notice': catalog['notice']}



## 1688-agent-workbench/backend/app/services/ecommerce_generation/engine.py

import json
import hashlib
from pathlib import Path
from PIL import Image
from .contracts import JobRequest, quality, prefer
from .provider import TYPE_RULES


def read_ocr(path):
    from rapidocr_onnxruntime import RapidOCR
    before=hashlib.sha256(path.read_bytes()).hexdigest()
    rows,_=RapidOCR()(str(path))
    assert hashlib.sha256(path.read_bytes()).hexdigest()==before
    return [{'box':b,'text':t,'confidence':float(c)} for b,t,c in rows or []]


def image_prompt(request,plan,size):
    return ('生成一张完整电商成品图，尺寸'+size+'。全部画面与中文由生图模型直接生成。'
     '第一张参考只锁定原商品身份，不参考任何历史生成图。'+TYPE_RULES[request.image_type]+
     '下面冻结文案必须逐字绘制，id不画入图。普通清晰中文印刷体，保留短说明小字，合理断行，不增加任何其他文字。'
     '不能改变商品颜色、Logo、图案、零件位置、结构、数量；不确定的部位不要臆造。'
     '\n商品规划：'+plan.model_dump_json()+'\n已确认资料：'+json.dumps(request.confirmed_facts,ensure_ascii=False))


def correction(request,plan,audit):
    return ('修正图1本任务当前最佳候选；图2为原始商品依据。保持当前画面设计、主体位置与全部文案。只修正下面明确问题；'
      '不可为了改字删除小字，不增加文字，不改变已正确商品。若存在商品结构问题，以图2为准纠正该部位。'
      '输出一张完整图。框坐标为原图像素提示，不是真实蒙版。请逐字核对冻结文案。'
      '\n冻结规划：'+plan.model_dump_json()+'\n问题及区域检查：'+json.dumps(audit,ensure_ascii=False))


class Engine:
    def __init__(self,store,provider,persist,ocr=read_ocr):
        self.store=store;self.provider=provider;self.persist=persist;self.ocr=ocr

    def run(self,ident,source):
        if not self.store.claim(ident):return
        job=self.store.get(ident);req=JobRequest.model_validate(job['request']);root=self.store.directory(ident)
        attempts=[];best=None;best_path=None
        try:
            # Durable original snapshot, no later filesystem source changes influence generation.
            raw=source.read_bytes();original=root/('original'+source.suffix);original.write_bytes(raw)
            self.store.update(ident,reference_sha256=hashlib.sha256(raw).hexdigest())
            plan=self.provider.plan(root/'plan-call',req,original)
            (root/'plan.json').write_text(plan.model_dump_json(indent=2),encoding='utf-8')
            self.store.update(ident,plan=plan.model_dump())
            size=req.size
            for index in range(req.max_iterations+1):
                self.store.update(ident,status='generating' if index==0 else 'correcting')
                prompt=image_prompt(req,plan,size) if index==0 else correction(req,plan,best)
                refs=[original] if index==0 else [best_path,original]
                path=self.provider.image(root/f'image-{index}',prompt,refs,size)
                # Preserve and expose the paid output even if later review fails.
                file_id=self.persist(path,job['owner'])
                attempt={'index':index,'file_id':file_id,'image_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'quality':None,'accepted':False}
                attempts.append(attempt);self.store.update(ident,status='reviewing',attempts=attempts)
                rows=self.ocr(path)
                (path.parent/'ocr.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
                review=self.provider.review(root/f'review-{index}',req,plan,original,path,rows)
                with Image.open(path) as image:canvas=image.size
                audit=quality(plan,review,rows,canvas)
                (path.parent/'quality.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
                attempt['quality']=audit
                accepted=best is None or prefer(best,audit)
                attempt['accepted']=accepted
                if accepted:
                    best=audit;best_path=path;self.store.update(ident,selected=index)
                self.store.update(ident,attempts=attempts)
                if best['passed']:break
                # Do not keep correcting the same best if a candidate failed to improve.
                if not accepted:break
            self.store.update(ident,status='completed' if best and best['passed'] else 'needs_review',attempts=attempts)
        except Exception as e:
            # No provider exception text, headers, keys, or request bodies in API/logs.
            self.store.update(ident,status='failed_or_uncertain',error=type(e).__name__,attempts=attempts)
        finally:
            calls=[]
            for f in sorted(root.glob('*/report.json')):
                try:calls.append({'stage':f.parent.name,**json.loads(f.read_text(encoding='utf-8'))})
                except (OSError,ValueError):pass
            self.store.update(ident,calls=calls,total_api_seconds=round(sum(c.get('elapsed_seconds',0) for c in calls),2),actual_cost=None)



## 1688-agent-workbench/backend/tests/test_ecommerce_approval.py

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import hashlib

import pytest
from PIL import Image
from fastapi.testclient import TestClient
from app.main import create_app
from app.config import Settings
from app.services.session_service import COOKIE_NAME, create_session_cookie


@pytest.fixture
def env(tmp_path, monkeypatch):
    import app.api.ecommerce_jobs as api
    calls=[]
    constructions=[]
    class Provider:
        def __init__(self, settings):
            constructions.append(1);self.settings=settings
        def plan(self, directory, request, source):
            calls.append((source.read_bytes(), self.settings.ecommerce_image_model, request.size))
            raise ValueError('fake provider stops before image output')
        def close(self): pass
    monkeypatch.setattr(api, 'Providers', Provider)
    settings=Settings(_env_file=None,database_url=f'sqlite:///{tmp_path}/test.db',storage_dir=tmp_path/'storage',
        frontend_dist_dir=tmp_path/'dist',internal_access_token='test-only',safety_hash_secret='test-only',
        ecommerce_generation_enabled=True,ecommerce_image_key='test-image',ecommerce_vision_key='test-vision')
    app=create_app(settings)
    app.state.test_provider_constructions=constructions
    with TestClient(app) as client:
        client.post('/api/session',json={'access_token':'test-only'})
        b=BytesIO();Image.new('RGB',(100,100),'white').save(b,format='PNG')
        raw=b.getvalue()
        f=client.post('/api/files',files={'file':('source.png',raw,'image/png')}).json()
        data={'request_id':'approval','reference_file_id':f['id'],'brief':'商品主图','image_type':'main','size':'1024x1024'}
        yield client, app, settings, data, calls, raw


def test_pending_creation_and_reads_never_execute_and_duplicate_approval_dispatches_once(env):
    c,app,s,data,calls,raw=env
    result=c.post('/api/ecommerce-jobs',json=data)
    assert result.status_code==202
    job=result.json();ident=job['id']
    assert job['status']=='waiting_confirmation' and calls==[]
    assert job['approval']['reference_sha256']==hashlib.sha256(raw).hexdigest()
    assert job['approval']['max_image_calls']==3
    assert job['approval']['size']=='1024x1024'
    assert c.get('/api/ecommerce-jobs/by-request/approval').json()['id']==ident
    assert c.get('/api/ecommerce-jobs/'+ident).json()['status']=='waiting_confirmation'
    assert c.post('/api/ecommerce-jobs',json=data).json()['id']==ident
    assert c.post('/api/ecommerce-jobs',json={**data,'brief':'changed'}).status_code==409
    assert calls==[]
    assert app.state.test_provider_constructions==[]
    with ThreadPoolExecutor(4) as pool:
        statuses=list(pool.map(lambda _:c.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':1}).status_code,range(4)))
    assert statuses==[200]*4
    app.state.ecommerce_executor.shutdown(wait=True)
    assert calls==[(raw,s.ecommerce_image_model,'1024x1024')]
    assert c.post('/api/ecommerce-jobs/'+ident+'/reject',json={'version':1}).status_code==409
    app.state.ecommerce_store.recover()
    assert c.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':1}).status_code==200
    assert len(calls)==1


@pytest.mark.parametrize('change,want', [('version',409),('expired',410),('model',409),('endpoint',409),('disabled',503),('key',503),('reference',409),('reject',409)])
def test_approval_fails_closed_without_provider_calls(env,change,want):
    c,app,s,data,calls,raw=env
    job=c.post('/api/ecommerce-jobs',json=data).json();ident=job['id'];version=1
    if change=='version':version=2
    if change=='expired':app.state.ecommerce_store.update(ident,approval={**job['approval'],'expires_at':'2000-01-01T00:00:00+00:00'})
    if change=='model':s.ecommerce_vision_model='changed'
    if change=='endpoint':s.ecommerce_image_base_url='https://changed.invalid/v1'
    if change=='disabled':s.ecommerce_generation_enabled=False
    if change=='key':s.ecommerce_image_key=None
    if change=='reference':next((s.storage_dir/'files').rglob('*.png')).write_bytes(raw+b'changed')
    if change=='reject':
        assert c.post('/api/ecommerce-jobs/'+ident+'/reject',json={'version':1}).json()['status']=='rejected'
        assert c.post('/api/ecommerce-jobs/'+ident+'/reject',json={'version':1}).status_code==200
    assert c.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':version}).status_code==want
    if change=='expired':
        assert c.get('/api/ecommerce-jobs/'+ident).json()['status']=='expired'
        assert c.post('/api/ecommerce-jobs/'+ident+'/approve',json={'version':1}).status_code==410
    assert calls==[]


def test_owner_validation_revision_and_size(env):
    c,app,s,data,calls,raw=env
    cap=c.get('/api/ecommerce-jobs/capabilities').json()
    assert cap['approval_available'] and not cap['execution_ready']
    assert c.post('/api/ecommerce-jobs',json={**data,'size':'1440x3120'}).status_code==422
    assert c.post('/api/ecommerce-jobs',json={**data,'configuration_revision':'old'}).status_code==422
    assert c.post('/api/ecommerce-jobs',json={**data,'conversation_id':'missing'}).status_code==404
    job=c.post('/api/ecommerce-jobs',json=data).json()
    c.cookies.clear();c.cookies.set(COOKIE_NAME,create_session_cookie(s,'other'))
    for suffix in ['/approve','/reject']:
        assert c.post('/api/ecommerce-jobs/'+job['id']+suffix,json={'version':1}).status_code==404
    assert c.get('/api/ecommerce-jobs/by-request/approval').status_code==404
    assert calls==[]


def test_approval_snapshots_source_and_configuration_before_executor_runs(env):
    from threading import Event
    c,app,s,data,calls,raw=env
    gate=Event();app.state.ecommerce_executor.submit(gate.wait)
    try:
        job=c.post('/api/ecommerce-jobs',json=data).json()
        assert c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).status_code==200
        original_model=s.ecommerce_image_model
        next((s.storage_dir/'files').rglob('*.png')).write_bytes(b'changed')
        s.ecommerce_image_model='changed'
    finally:gate.set()
    app.state.ecommerce_executor.shutdown(wait=True)
    assert calls==[(raw,original_model,'1024x1024')]


def test_truncated_pixels_rejected_at_creation(env):
    c,app,s,data,calls,raw=env
    b=BytesIO();Image.new('RGB',(100,100),'white').save(b,format='JPEG')
    f=c.post('/api/files',files={'file':('bad.jpg',b.getvalue()[:-40],'image/jpeg')}).json()
    assert c.post('/api/ecommerce-jobs',json={**data,'reference_file_id':f['id']}).status_code==422
    assert calls==[]


@pytest.mark.parametrize('setting', ['ecommerce_generation_enabled','ecommerce_image_key','ecommerce_vision_key'])
def test_creation_requires_enabled_and_both_keys(env,setting):
    c,app,s,data,calls,raw=env
    setattr(s,setting,False if setting.endswith('enabled') else None)
    assert c.post('/api/ecommerce-jobs',json=data).status_code==503
    assert c.get('/api/ecommerce-jobs/by-request/approval').status_code==404
    assert calls==[]


def test_restart_never_replays_approved_queue_and_retains_pending(env):
    from threading import Event
    c,app,s,data,calls,raw=env
    gate=Event();app.state.ecommerce_executor.submit(gate.wait)
    try:
        pending=c.post('/api/ecommerce-jobs',json={**data,'request_id':'pending'}).json()
        job=c.post('/api/ecommerce-jobs',json=data).json()
        c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1})
        app.state.ecommerce_store.recover()
        assert c.get('/api/ecommerce-jobs/'+job['id']).json()['status']=='interrupted'
        assert c.get('/api/ecommerce-jobs/'+pending['id']).json()['status']=='waiting_confirmation'
        assert c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).status_code==200
    finally:gate.set()
    app.state.ecommerce_executor.shutdown(wait=True)
    assert calls==[]


def test_failed_submission_is_not_retried(env):
    c,app,s,data,calls,raw=env
    job=c.post('/api/ecommerce-jobs',json=data).json()
    app.state.ecommerce_executor.shutdown(wait=True)
    assert c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).json()['status']=='failed_or_uncertain'
    assert c.post('/api/ecommerce-jobs/'+job['id']+'/approve',json={'version':1}).json()['status']=='failed_or_uncertain'
    assert calls==[]


def test_zero_iteration_summary_and_non_secret_revision(env):
    c,app,s,data,calls,raw=env
    cap=c.get('/api/ecommerce-jobs/capabilities').json()
    job=c.post('/api/ecommerce-jobs',json={**data,'max_iterations':0,'configuration_revision':cap['model']['configuration_revision']}).json()
    assert job['approval']['max_image_calls']==1
    assert job['approval']['planning_calls']==2 and job['approval']['max_review_calls']==1
    assert job['approval']['manual_acceptance_required']
    assert job['approval']['configuration_revision']==cap['model']['configuration_revision']
    preparation=c.post('/api/ecommerce-jobs/prepare',json={'brief':'商品主图','image_type':'main','size':'1024x1024',
        'references':[{'file_id':data['reference_file_id'],'role':'product'}]}).json()
    assert preparation['model']['configuration_revision']==cap['model']['configuration_revision']
    assert s.ecommerce_image_base_url not in str(job) and 'test-image' not in str(job)
    s.ecommerce_vision_model='other'
    assert c.get('/api/ecommerce-jobs/capabilities').json()['model']['configuration_revision']!=cap['model']['configuration_revision']



## runninghub-clone/src/imagePreparationState.js

export function createImagePreparation(api,{storage=null,requestId=()=>crypto.randomUUID(),conversationId=null}={}) {
  let state={phase:'idle',busy:false,catalog:null,result:null,error:'',uncertain:false,uploaded:[],job:null,requestKey:null};
  let epoch=0,disposed=false,owner=null;
  const files=new Map(),listeners=new Set();
  const snapshot=()=>structuredClone(state);
  const emit=changes=>{state={...state,...changes};if(!disposed)for(const fn of listeners)fn(snapshot())};
  const active=version=>!disposed&&version===epoch;
  const reset=()=>{epoch++;owner=null;files.clear();emit({phase:'anonymous',catalog:null,result:null,busy:false,uploaded:[],job:null,requestKey:null,uncertain:false,error:'身份已变更，请重新打开检查窗口。'})};
  const storageKey=()=>`image-job-request-v1:${owner}`;
  const terminal=job=>['completed','needs_review','rejected','expired','interrupted','failed_or_uncertain'].includes(job?.status);
  const unsubscribe=api.onAuthChange?.(reset)??(()=>{});
  async function identity(version){
    let session;
    try{session=await api.getSession()}
    catch(error){if(active(version))reset();throw error}
    if(!active(version))return false;
    if(owner!==null&&owner!==session.user.id){reset();return false}
    owner=session.user.id;return true;
  }
  async function start(){
    if(disposed||state.busy)return false;
    const version=epoch;emit({phase:'loading',busy:true,error:''});
    try{
      if(!await identity(version))return false;
      const catalog=await api.getImageCapabilities();
      if(!active(version))return false;
      if(!await identity(version))return false;
      const saved=storage?.getItem(storageKey());
      emit({phase:'ready',catalog,requestKey:saved||null});
      if(saved)await readJob(version);
      return true;
    }catch(error){if(active(version))emit({phase:error.status===401?'anonymous':'error',error:error.message});return false}
    finally{if(active(version))emit({busy:false})}
  }
  async function prepare(input,attachments){
    if(disposed||state.busy||state.uncertain||state.requestKey||state.phase!=='ready')return false;
    // Snapshot parameters/roles before any await; changes during upload cannot mix requests.
    const body=structuredClone(input),items=attachments.map(item=>({...item}));
    const version=epoch;let uploading=false;
    emit({busy:true,result:null,error:''});
    try{
      if(!await identity(version))return false;
      const references=[];
      for(const item of items){
        if(!files.has(item.file)){
          if(!await identity(version))return false;
          uploading=true;
          const uploaded=await api.uploadImage(item.file);
          uploading=false;
          if(!active(version))return false;
          if(!await identity(version))return false;
          if(uploaded.status!=='ready')throw new Error('上传文件尚不可用，请检查资料库。');
          files.set(item.file,uploaded.id);
          emit({uploaded:[...state.uploaded,{id:uploaded.id,name:item.name}]});
        }
        references.push({file_id:files.get(item.file),role:item.role});
      }
      if(!await identity(version))return false;
      const result=await api.prepareImage({...body,model_id:state.catalog.model.id,references});
      if(!active(version))return false;
      if(!await identity(version))return false;
      emit({result});return true;
    }catch(error){
      if(active(version))emit({error:error.message+(uploading?' 上传结果未确认，请先在资料库核对，勿反复提交。':''),uncertain:uploading});
      return false;
    }finally{if(active(version))emit({busy:false})}
  }
  function invalidate(){if(!state.busy&&!state.requestKey)emit({result:null,error:''})}
  async function readJob(version){
    try{
      if(!await identity(version))return false;
      const job=await api.getImageJobByRequest(state.requestKey);
      if(!active(version)||!await identity(version))return false;
      emit({job,uncertain:false,error:''});return true;
    }catch(error){if(active(version))emit({uncertain:true,error:error.status===404?'暂未查到这次申请，请稍后核对。为防止重复，不会自动重新提交。':error.message});return false}
  }
  async function refreshJob(){
    if(disposed||state.busy||!state.requestKey||state.phase!=='ready')return false;
    const version=epoch;emit({busy:true,error:''});
    try{return await readJob(version)}finally{if(active(version))emit({busy:false})}
  }
  async function requestApproval({maxIterations=0}={}){
    if(disposed||state.busy||state.uncertain||state.requestKey||state.phase!=='ready'||!state.result?.valid||!state.catalog?.approval_available)return false;
    if(!Number.isInteger(maxIterations)||maxIterations<0||maxIterations>4)return false;
    const input=structuredClone(state.result.normalized),version=epoch;
    const revision=state.result.model?.configuration_revision??state.catalog.model.configuration_revision;
    if(!revision)return false;
    emit({busy:true,error:''});let posted=false;
    try{
      if(!await identity(version))return false;
      const key=requestId();
      // Only a recovery pointer is device-local. The server owns all task/approval data.
      // Save BEFORE the write so closing/reloading cannot silently create a new request.
      storage?.setItem(storageKey(),key);
      emit({requestKey:key});posted=true;
      const job=await api.createImageJob({request_id:key,reference_file_id:input.references[0].file_id,
        brief:input.brief,image_type:input.image_type,size:input.size,sku_label:input.sku_label||null,
        confirmed_facts:input.confirmed_facts??[],max_iterations:maxIterations,configuration_revision:revision,
        ...(conversationId?{conversation_id:conversationId}:{})});
      if(!active(version)||!await identity(version))return false;
      emit({job});return true;
    }catch(error){
      if(active(version)){
        // Deterministic validation failures create no job. Unknown delivery keeps its pointer.
        if(posted&&[400,401,403,404,422,503].includes(error.status)){
          storage?.setItem(storageKey(),'');emit({requestKey:null});posted=false;
        }
        emit({error:error.message+(posted?' 请核对任务，勿重复申请。':''),uncertain:posted});
      }
      return false;
    }finally{if(active(version))emit({busy:false})}
  }
  async function decide(action){
    if(disposed||state.busy||state.uncertain||state.phase!=='ready'||state.job?.status!=='waiting_confirmation'||!['approve','reject'].includes(action))return false;
    const version=epoch,job=structuredClone(state.job);emit({busy:true,error:''});
    try{
      if(!await identity(version))return false;
      const result=await api[action==='approve'?'approveImageJob':'rejectImageJob'](job.id,{version:job.approval.version});
      if(!active(version)||!await identity(version))return false;
      emit({job:result});return true;
    }catch(error){if(active(version))emit({uncertain:true,error:`${error.message} 请先核对任务状态，不会自动重试。`});return false}
    finally{if(active(version))emit({busy:false})}
  }
  function newJob(){
    if(disposed||state.busy||state.uncertain||!terminal(state.job))return false;
    try{storage?.setItem(storageKey(),'')}catch{emit({error:'无法清除本机任务指针，请检查浏览器存储设置。'});return false}
    emit({job:null,requestKey:null,result:null,error:''});return true;
  }
  return {snapshot,start,prepare,invalidate,requestApproval,decide,refreshJob,newJob,subscribe(fn){listeners.add(fn);fn(snapshot());return()=>listeners.delete(fn)},
    dispose(){disposed=true;epoch++;files.clear();listeners.clear();unsubscribe()}};
}



## runninghub-clone/src/imagePreparation.js

import {createImagePreparation} from './imagePreparationState.js';
import {lockModalEnvironment} from './modalEnvironment.js';
import {resolveItemSize} from './creationParameters.js';

const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const roles={product:'商品图',style:'风格图',model:'模特图'};

export function openImagePreparation(doc,{api,draft,parameters,attachments,anchor,conversationId=null}){
  const win=doc.defaultView,flow=createImagePreparation(api,{storage:win.sessionStorage,conversationId});
  const items=attachments.map(item=>({...item}));
  const dialog=doc.createElement('div');dialog.className='ia-creation-dialog-backdrop';dialog.dataset.ipDialog='';
  const initial=resolveItemSize(parameters,'main-1');
  dialog.innerHTML=`<section class="ia-creation-dialog" role="dialog" aria-modal="true" aria-labelledby="ip-title">
    <header><div><h2 id="ip-title">单张电商生图</h2><small>检查参数 → 提交申请 → 人工确认</small></div><button type="button" data-ip-action="close" aria-label="关闭生图窗口">×</button></header>
    <div class="ia-creation-dialog__scroll">
      <div data-ip-preparation>
      <p data-ip-model>读取当前后端配置…</p>
      <fieldset data-ip-fields class="ia-size-editor"><div class="ia-parameter-fields">
        <label><span>图片用途</span><select data-ip-field="image_type"><option value="main">主图</option><option value="detail">详情长图</option><option value="sku">SKU图</option></select></label>
        <label><span>单张编号（读取组设置／单张覆盖）</span><input data-ip-field="index" value="1" inputmode="numeric"></label>
        <label><span>本次尺寸（宽x高）</span><input data-ip-field="size" value="${initial.width}x${initial.height}"></label>
        <label><span>SKU规格名称（仅SKU必填）</span><input data-ip-field="sku_label" maxlength="80"></label>
        <label><span>自动修正次数上限</span><select data-ip-field="max_iterations"><option value="0">不自动修正（最多生成1次）</option><option value="1">最多修正1次（共2次）</option><option value="2">最多修正2次（共3次）</option></select></label>
      </div><p data-ip-size-note></p><button class="ia-button" type="button" data-ip-action="engine-size">使用引擎现有请求尺寸</button>
      <label style="display:block;margin-top:12px"><span>本次需求</span><textarea data-ip-field="brief" maxlength="3000" rows="3" style="width:100%;box-sizing:border-box">${escape(draft)}</textarea></label></fieldset>
      <p>此处修改只用于本次单张申请，不改写聊天草稿或图片组设置。整套素材请在 Agent 中先规划。</p>
      <ul>${items.map(item=>`<li>${escape(item.name)} · ${escape(roles[item.role]??item.role)}</li>`).join('')||'<li>尚未选择商品原图；可关闭后添加。</li>'}</ul>
      <p>上传检查、提交申请均不调用模型。只有你点击“确认并开始生成”才执行付费生成、规划与质检；关闭窗口不取消任务或删除文件。</p>
      <p data-ip-uploads></p><div data-ip-result aria-live="polite"></div></div><p data-ip-error role="alert"></p><div data-ip-job aria-live="polite"></div>
    </div><footer><button class="ia-button" type="button" data-ip-action="close">关闭</button><button class="ia-button" type="button" data-ip-action="refresh" hidden>核对任务状态</button><button class="ia-button" type="button" data-ip-action="new" hidden>另开一张任务</button><button class="ia-button" type="button" data-ip-action="reject" hidden>拒绝本次申请</button><button class="ia-button primary" type="button" data-ip-action="approve" hidden>确认并开始生成</button><button class="ia-button" type="button" data-ip-action="request" hidden disabled>提交生图申请（不计费）</button><button class="ia-button primary" type="button" data-ip-action="check" disabled>上传并检查参数</button></footer>
    </section>`;
  doc.body.append(dialog);const release=lockModalEnvironment(doc,dialog);
  const $=selector=>dialog.querySelector(selector);
  let disposed=false,state=flow.snapshot(),revision=0,submittedRevision=-1;
  const field=name=>$(`[data-ip-field="${name}"]`);
  function sizeNote(){
    const sizes=state.catalog?.types?.[field('image_type').value]?.sizes??[];
    $('[data-ip-size-note]').textContent=sizes.length?`现有引擎请求尺寸：${sizes.join('、')}；供应商能力待实测。不会自动替换上面的尺寸。`:'暂未获得尺寸配置。';
    $('[data-ip-action="engine-size"]').disabled=!sizes.length||state.busy||Boolean(state.requestKey);
  }
  function invalidate(){revision++;flow.invalidate();$('[data-ip-result]').textContent='';$('[data-ip-error]').textContent=''}
  function renderJob(){
    const job=state.job;
    if(!job){$('[data-ip-job]').textContent=state.requestKey?'正在核对本次申请；关闭后重新打开此窗口也只会查询，不会重新提交。':'';return}
    const statuses={waiting_confirmation:'等待你确认',queued:'已排队',planning:'正在规划',generating:'正在生成',reviewing:'正在质检',correcting:'正在修正',completed:'自动质检通过，尚未人工采用',needs_review:'需要人工检查候选图',rejected:'已拒绝，未执行本次申请',expired:'申请已过期',interrupted:'任务中断，不会自动重放',failed_or_uncertain:'失败或结果未确认，可能已计费'};
    const a=job.approval??{},r=job.request??{};
    $('[data-ip-job]').innerHTML=`<h3>${escape(statuses[job.status]??job.status)}</h3><p>任务：${escape(job.id)}</p>
      <dl><dt>需求</dt><dd>${escape(r.brief)}</dd><dt>模型</dt><dd>生图：${escape(a.image_model)}；规划／质检：${escape(a.vision_model)}</dd>
      <dt>图片</dt><dd>${escape({main:'主图',detail:'详情长图',sku:'SKU图'}[r.image_type]??r.image_type)} · ${escape(a.size??r.size)}${r.sku_label?' · SKU：'+escape(r.sku_label):''}</dd>
      <dt>参考图</dt><dd>${escape(r.reference_file_id)} · 指纹 ${escape(a.reference_sha256?.slice(0,12)??'')}</dd>
      <dt>生成范围</dt><dd>最多 ${escape(a.max_image_calls)} 次生图（含修正）；另有规划与质检调用，按供应商实际用量计费，失败也可能计费。</dd>
      ${r.confirmed_facts?.length?`<dt>已确认资料</dt><dd>${r.confirmed_facts.map(escape).join('；')}</dd>`:''}
      ${r.conversation_id?`<dt>来源对话</dt><dd>${escape(r.conversation_id)}</dd>`:''}
      <dt>审批有效期</dt><dd>${escape(a.expires_at?new Date(a.expires_at).toLocaleString():'—')}</dd></dl>
      <p>仅批准本次生成和上述范围内的修正，不代表采用图片，也不会发布到外部平台。</p>
      ${job.error?`<p role="alert">${escape(job.error)}</p>`:''}
      ${job.attempts?.length?`<p>已保存 ${job.attempts.length} 张候选图。${job.attempts.map((item,index)=>item.file_id?`<a href="/api/files/${encodeURIComponent(item.file_id)}/content" target="_blank" rel="noopener">下载候选 ${index+1}</a>`:'').join(' · ')}</p>`:''}`;
  }
  const unsub=flow.subscribe(value=>{
    state=value;if(disposed)return;
    $('[data-ip-fields]').disabled=state.busy||state.phase!=='ready'||Boolean(state.requestKey);
    $('[data-ip-preparation]').hidden=Boolean(state.requestKey);
    $('[data-ip-action="check"]').hidden=Boolean(state.requestKey);
    $('[data-ip-action="check"]').disabled=state.busy||state.phase!=='ready'||state.uncertain||Boolean(state.requestKey);
    $('[data-ip-action="check"]').textContent=state.busy?'正在检查…':'上传并检查参数';
    $('[data-ip-model]').textContent=state.catalog?`当前生图模型：${state.catalog.model.request_model} · 能力待实测；指定 Skill 尚未接入此电商引擎。`:'读取当前配置；如未登录，请先到账号入口登录。';
    $('[data-ip-error]').textContent=state.error;
    $('[data-ip-uploads]').textContent=state.uploaded.length?`已上传：${state.uploaded.map(x=>x.name).join('、')}。关闭后仍保存在资料库。`:'';
    if(state.result&&submittedRevision===revision){
      $('[data-ip-result]').innerHTML=state.result.valid?'<p>参数检查通过，尚未批准或生成图片。提交申请后请核对审批摘要。</p>':`<ul>${state.result.issues.map(issue=>`<li>${escape(issue.message)}</li>`).join('')}</ul>`;
    }else if(!state.result)$('[data-ip-result]').textContent='';
    const ready=state.phase==='ready'&&!state.busy&&!state.uncertain;
    const request=$('[data-ip-action="request"]');request.hidden=Boolean(state.requestKey)||!state.catalog?.approval_available;
    request.disabled=!ready||!state.result?.valid||submittedRevision!==revision;
    for(const action of ['approve','reject']){const el=$(`[data-ip-action="${action}"]`);el.hidden=state.job?.status!=='waiting_confirmation';el.disabled=!ready}
    $('[data-ip-action="refresh"]').hidden=!state.requestKey;$('[data-ip-action="refresh"]').disabled=state.busy||state.phase!=='ready';
    $('[data-ip-action="new"]').hidden=!['completed','needs_review','rejected','expired','interrupted','failed_or_uncertain'].includes(state.job?.status);$('[data-ip-action="new"]').disabled=!ready;
    renderJob();sizeNote();
  });
  function click(event){
    const target=event.target.closest?.('[data-ip-action]');if(!target||!dialog.contains(target))return;
    event.preventDefault();event.stopImmediatePropagation();
    const action=target.dataset.ipAction;
    if(action==='close'){dispose();return}
    if(state.busy||state.phase!=='ready')return;
    if(action==='request'){void flow.requestApproval({maxIterations:Number(field('max_iterations').value)});return}
    if(action==='approve'||action==='reject'){void flow.decide(action);return}
    if(action==='refresh'){void flow.refreshJob();return}
    if(action==='new'){flow.newJob();invalidate();return}
    if(action==='engine-size'){
      const size=state.catalog?.types?.[field('image_type').value]?.sizes?.[0];
      if(size){field('size').value=size;invalidate()}
    }
    if(action==='check'){
      submittedRevision=revision;
      void flow.prepare(Object.fromEntries(['brief','image_type','size','sku_label'].map(name=>[name,field(name).value])),items);
    }
  }
  function changed(event){
    if(!dialog.contains(event.target)||!event.target.dataset.ipField)return;
    invalidate();
    if(['image_type','index'].includes(event.target.dataset.ipField)){
      try{const size=resolveItemSize(parameters,`${field('image_type').value}-${field('index').value}`);field('size').value=`${size.width}x${size.height}`}
      catch(error){field('size').value='';$('[data-ip-error]').textContent=error.message}
      sizeNote();
    }
  }
  function key(event){
    if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();dispose()}
    if(event.key==='Tab'){
      const controls=[...dialog.querySelectorAll('button,input,select,textarea,a[href]')].filter(el=>!el.disabled&&!el.hidden&&!el.closest('[hidden],fieldset[disabled]'));
      if(!controls.length)return;
      const current=controls.indexOf(doc.activeElement);
      if(event.shiftKey&&current<=0){event.preventDefault();controls.at(-1).focus()}
      else if(!event.shiftKey&&(current<0||current===controls.length-1)){event.preventDefault();controls[0].focus()}
    }
  }
  win.addEventListener('click',click,true);win.addEventListener('keydown',key,true);dialog.addEventListener('input',changed);dialog.addEventListener('change',changed);
  function dispose(){
    if(disposed)return;disposed=true;unsub();flow.dispose();release();dialog.remove();
    win.removeEventListener('click',click,true);win.removeEventListener('keydown',key,true);
    if(anchor?.isConnected)anchor.focus({preventScroll:true});
  }
  $('[data-ip-action="close"]').focus();void flow.start();return dispose;
}



## runninghub-clone/src/backendClient.js

const failure=(code,message,status=0)=>Object.assign(new Error(message),{code,status});
const invalid=status=>failure('invalid_response','后端返回了无法识别的数据，请检查后端与代理配置。',status);
const validSession=data=>data?.authenticated===true&&typeof data.user?.id==='string';
const validImageJob=data=>typeof data?.id==='string'&&typeof data.status==='string'&&typeof data.request?.request_id==='string'&&Array.isArray(data.attempts)&&
  (data.status!=='waiting_confirmation'||(Number.isInteger(data.approval?.version)&&data.approval.version>0&&typeof data.approval.expires_at==='string'));

export function createBackendClient(fetchImpl=globalThis.fetch.bind(globalThis)){
  let pendingAuth=Promise.resolve(),logoutError=null;
  const authListeners=new Set();
  async function request(path,{signal,method='GET',body,form}={},validate){
    let response;
    try{response=await fetchImpl(path,{method,signal,credentials:'same-origin',cache:'no-store',...(form?{body:form}:body===undefined?{}:{headers:{'content-type':'application/json'},body:JSON.stringify(body)})})}
    catch(error){if(error.name==='AbortError')throw error;throw failure('network_error','无法连接后端，请确认服务已启动后重试。')}
    if(response.status===204&&method==='DELETE')return null;
    let data=null;
    try{const text=await response.text();if(text&&response.headers.get('content-type')?.includes('application/json'))data=JSON.parse(text)}
    catch(error){if(error.name==='AbortError')throw error}
    if(!response.ok){
      const detail=data?.error||data?.detail;
      throw failure(typeof detail?.code==='string'?detail.code:'request_failed',typeof detail?.message==='string'?detail.message:(typeof detail==='string'?detail.slice(0,500):(response.status===401?'请登录后查看。':`服务暂时不可用（${response.status}），请重试。`)),response.status);
    }
    if(data===null||(validate&&!validate(data)))throw invalid(response.status);
    return data;
  }
  // Authentication mutations outlive a panel. Serialize them and let a new
  // panel wait for the cookie response before checking its session.
  function mutate(method,body){
    for(const listener of authListeners)listener();
    const operation=pendingAuth.then(async()=>{
      try{const result=await request('/api/session',{method,body},method==='POST'?validSession:undefined);logoutError=null;return result}
      catch(error){if(method==='DELETE')logoutError=failure('logout_unconfirmed','退出未确认，请重试退出登录。',401);throw error}
    });
    pendingAuth=operation.then(()=>{},()=>{});
    return operation;
  }
  return {
    onAuthChange(listener){authListeners.add(listener);return()=>authListeners.delete(listener)},
    getSession:async options=>{await pendingAuth;if(logoutError)throw logoutError;return request('/api/session',options,validSession)},
    login:access_token=>mutate('POST',{access_token}),
    logout:()=>mutate('DELETE'),
    listConversations:options=>request('/api/conversations',options,data=>Array.isArray(data)&&data.every(row=>typeof row?.id==='string'&&typeof row.title==='string')),
    getConversation:(id,options)=>request(`/api/conversations/${encodeURIComponent(id)}`,options,data=>typeof data?.id==='string'&&typeof data.title==='string'&&Array.isArray(data.messages)&&data.messages.every(message=>message&&typeof message.id==='string'&&typeof message.role==='string')),
    createConversation:body=>request('/api/conversations',{method:'POST',body},data=>typeof data?.id==='string'&&typeof data.title==='string'),
    sendAgentMessage:(id,body)=>request(`/api/conversations/${encodeURIComponent(id)}/agent/messages`,{method:'POST',body},data=>typeof data?.user?.id==='string'&&typeof data?.assistant?.id==='string'&&Array.isArray(data.actions)),
    deleteMessage:(id,messageId)=>request(`/api/conversations/${encodeURIComponent(id)}/messages/${encodeURIComponent(messageId)}`,{method:'DELETE'}),
    listModels:options=>request('/api/models',options,data=>Array.isArray(data?.models)&&data.models.every(row=>typeof row?.mode==='string'&&typeof row.model==='string'&&Array.isArray(row.reasoning_efforts))),
    listTasks:options=>request('/api/tasks',options,data=>Array.isArray(data)&&data.every(row=>typeof row?.id==='string'&&typeof row.status==='string')),
    listConfirmations:options=>request('/api/confirmations?status=pending',options,data=>Array.isArray(data)&&data.every(row=>typeof row?.id==='string'&&typeof row.task_id==='string'&&typeof row.action_type==='string'&&Array.isArray(row.missing_fields))),
    getAgentWorkStatus:(id,options)=>request(`/api/conversations/${encodeURIComponent(id)}/agent/status`,options,data=>typeof data?.running==='boolean'&&(!data.running||typeof data.task?.id==='string')),
    getImageCapabilities:options=>request('/api/ecommerce-jobs/capabilities',options,data=>typeof data?.model?.id==='string'&&typeof data.model.request_model==='string'&&data.execution_ready===false&&data.types&&Object.values(data.types).every(row=>Array.isArray(row.sizes)&&row.sizes.every(size=>typeof size==='string'))),
    prepareImage:(body,options={})=>request('/api/ecommerce-jobs/prepare',{...options,method:'POST',body},data=>typeof data?.valid==='boolean'&&data.execution_ready===false&&Array.isArray(data.issues)&&data.issues.every(issue=>typeof issue?.code==='string'&&typeof issue.message==='string')&&data.normalized&&typeof data.normalized.size==='string'),
    uploadImage:file=>{const form=new FormData();form.append('file',file,file.name);return request('/api/files',{method:'POST',form},data=>typeof data?.id==='string'&&typeof data.status==='string')},
    createImageJob:body=>request('/api/ecommerce-jobs',{method:'POST',body},validImageJob),
    approveImageJob:(id,body)=>request(`/api/ecommerce-jobs/${encodeURIComponent(id)}/approve`,{method:'POST',body},validImageJob),
    rejectImageJob:(id,body)=>request(`/api/ecommerce-jobs/${encodeURIComponent(id)}/reject`,{method:'POST',body},validImageJob),
    getImageJobByRequest:(id,options)=>request(`/api/ecommerce-jobs/by-request/${encodeURIComponent(id)}`,options,validImageJob),
  };
}



## runninghub-clone/tests/image-approval.test.mjs

import test from 'node:test';
import assert from 'node:assert/strict';
import {createImagePreparation} from '../src/imagePreparationState.js';
import {createBackendClient} from '../src/backendClient.js';

const data={brief:'杯子白底主图',image_type:'main',size:'1024x1024',sku_label:''};
const normalized={...data,references:[{file_id:'file-1',role:'product'}],confirmed_facts:[]};
const job={id:'job-1',status:'waiting_confirmation',request:{request_id:'request-1',...data},attempts:[],approval:{version:1,expires_at:'2099-01-01T00:00:00Z',size:'1024x1024',image_model:'image-model',vision_model:'vision',max_image_calls:1}};
const storage=()=>{const map=new Map();return{getItem:k=>map.get(k)??null,setItem:(k,v)=>map.set(k,v)}};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(overrides={},saved=storage()){
  const sent=[];let listener;
  const api={getSession:async()=>({user:{id:'u'}}),onAuthChange:fn=>{listener=fn;return()=>{}},
    getImageCapabilities:async()=>({approval_available:true,model:{id:'configured-default',configuration_revision:'rev-1'},types:{}}),
    prepareImage:async body=>({valid:true,execution_ready:false,issues:[],normalized:{...normalized,...body,references:normalized.references},model:{configuration_revision:'rev-1'}}),
    createImageJob:async body=>{sent.push(['create',body]);return structuredClone(job)},
    approveImageJob:async(id,body)=>{sent.push(['approve',id,body]);return{...job,status:'queued'}},
    rejectImageJob:async(id,body)=>{sent.push(['reject',id,body]);return{...job,status:'rejected'}},
    getImageJobByRequest:async id=>{sent.push(['lookup',id]);return structuredClone(job)},...overrides};
  return{flow:createImagePreparation(api,{storage:saved,requestId:()=> 'request-1',conversationId:'conversation-1'}),sent,logout:()=>listener()};
}

test('valid check never creates a task; separate request and approval freeze exact size/revision',async()=>{
  const {flow,sent}=fixture();await flow.start();await flow.prepare(data,[]);assert.deepEqual(sent,[]);
  assert.equal(await flow.requestApproval({maxIterations:0}),true);
  assert.equal(sent[0][1].size,'1024x1024');assert.equal(sent[0][1].configuration_revision,'rev-1');
  assert.equal(sent[0][1].conversation_id,'conversation-1');assert.equal(sent[0][1].max_iterations,0);
  assert.equal(flow.snapshot().job.status,'waiting_confirmation');assert.equal(sent.length,1);
  await flow.decide('approve');assert.deepEqual(sent[1],['approve','job-1',{version:1}]);
  assert.equal(flow.snapshot().job.status,'queued');assert.equal(await flow.decide('approve'),false);
});

test('editing invalidates checked parameters; invalid/unchecked state cannot create',async()=>{
  const {flow,sent}=fixture();await flow.start();assert.equal(await flow.requestApproval(),false);
  await flow.prepare(data,[]);flow.invalidate();assert.equal(await flow.requestApproval(),false);assert.deepEqual(sent,[]);
});

test('creation double click and reopen after lost response never resubmits',async()=>{
  const saved=storage();let release;
  const {flow,sent}=fixture({createImageJob:()=>new Promise(resolve=>release=resolve)},saved);
  await flow.start();await flow.prepare(data,[]);const pending=flow.requestApproval();await tick();
  assert.equal(await flow.requestApproval(),false);flow.dispose();release(job);await pending;
  const second=fixture({},saved);await second.flow.start();
  assert.deepEqual(second.sent,[['lookup','request-1']]);assert.equal(second.flow.snapshot().job.id,'job-1');
  assert.equal(await second.flow.requestApproval(),false);assert.deepEqual(sent,[]);
});

test('uncertain approval locks decisions until read-only recovery; no automatic retry',async()=>{
  let count=0;const {flow,sent}=fixture({approveImageJob:async()=>{count++;throw new Error('connection lost')},getImageJobByRequest:async()=>({...job,status:'generating'})});
  await flow.start();await flow.prepare(data,[]);await flow.requestApproval();await flow.decide('approve');
  assert.equal(flow.snapshot().uncertain,true);assert.equal(await flow.decide('approve'),false);assert.equal(count,1);
  await flow.refreshJob();assert.equal(flow.snapshot().job.status,'generating');assert.equal(flow.snapshot().uncertain,false);
  assert.equal(sent.filter(x=>x[0]==='create').length,1);
});

test('auth switch during approval drops private job response',async()=>{
  let user='u',release;const {flow}=fixture({getSession:async()=>({user:{id:user}}),approveImageJob:()=>new Promise(resolve=>release=resolve)});
  await flow.start();await flow.prepare(data,[]);await flow.requestApproval();const pending=flow.decide('approve');await tick();
  user='other';release({...job,status:'queued'});await pending;
  assert.equal(flow.snapshot().phase,'anonymous');assert.equal(flow.snapshot().job,null);
});

test('reject never approves and terminal reset does not delete server job',async()=>{
  const {flow,sent}=fixture();await flow.start();await flow.prepare(data,[]);await flow.requestApproval();
  assert.equal(flow.newJob(),false);await flow.decide('reject');assert.equal(flow.newJob(),true);
  assert.equal(flow.snapshot().job,null);assert.equal(sent.filter(x=>x[0]==='approve').length,0);
});

test('API approval is explicit JSON POST with cookie and version; lookup is read only',async()=>{
  const sent=[];const api=createBackendClient(async(path,options)=>{sent.push({path,...options});return new Response(JSON.stringify(job),{headers:{'content-type':'application/json'}})});
  await api.createImageJob({request_id:'request-1'});await api.approveImageJob('job-1',{version:1});await api.rejectImageJob('job-1',{version:1});await api.getImageJobByRequest('request/1');
  assert.deepEqual(sent.map(x=>[x.method,x.path]),[['POST','/api/ecommerce-jobs'],['POST','/api/ecommerce-jobs/job-1/approve'],['POST','/api/ecommerce-jobs/job-1/reject'],['GET','/api/ecommerce-jobs/by-request/request%2F1']]);
  assert.equal(sent[1].credentials,'same-origin');assert.deepEqual(JSON.parse(sent[1].body),{version:1});
});

test('storage failure blocks task creation rather than losing its recovery pointer',async()=>{
  const {flow,sent}=fixture({}, {getItem:()=>null,setItem:()=>{throw new Error('storage blocked')}});
  await flow.start();await flow.prepare(data,[]);assert.equal(await flow.requestApproval(),false);
  assert.deepEqual(sent,[]);assert.equal(flow.snapshot().requestKey,null);
});



## runninghub-clone/tests/image-preparation-dom.test.mjs

import test from 'node:test';
import assert from 'node:assert/strict';
import {JSDOM} from 'jsdom';
import {openImagePreparation} from '../src/imagePreparation.js';
const tick=()=>new Promise(resolve=>setTimeout(resolve,15));

test('dialog reads until explicit upload/check and invalidates old verdict after edits',async t=>{
  const dom=new JSDOM('<button id="trigger">准备创作</button>',{url:'http://localhost'});t.after(()=>dom.window.close());
  const doc=dom.window.document;let uploaded=0,body;
  const api={getSession:async()=>({user:{id:'u'}}),getImageCapabilities:async()=>({model:{id:'configured-default',request_model:'<img src=x>',verification:'unchecked'},types:{main:{sizes:['1024x1024']},detail:{sizes:['1440x3120']},sku:{sizes:['1024x1024']}}}),
    uploadImage:async()=>{uploaded++;return{id:'f',status:'ready'}},prepareImage:async input=>{body=input;return{valid:false,execution_ready:false,issues:[{code:'unsupported_size',message:'尺寸未接入'}],normalized:input}}};
  const params={groups:{main:{width:2048,height:2048},detail:{width:1728,height:2304},sku:{width:2048,height:2048}},overrides:{}};
  const dispose=openImagePreparation(doc,{api,draft:'杯子主图',parameters:params,attachments:[{name:'cup.png',file:new File(['x'],'cup.png'),role:'product'}],anchor:doc.querySelector('button')});t.after(dispose);
  await tick();assert.equal(uploaded,0);assert.equal(doc.querySelector('[data-ip-model] img'),null);
  assert.equal(doc.querySelector('[data-ip-field="size"]').value,'2048x2048');
  doc.querySelector('[data-ip-action="check"]').click();await tick();
  assert.equal(uploaded,1);assert.equal(body.size,'2048x2048');
  assert.match(doc.querySelector('[data-ip-result]').textContent,/尺寸未接入/);
  assert.equal(params.groups.main.width,2048);
  doc.querySelector('[data-ip-action="engine-size"]').click();
  assert.equal(doc.querySelector('[data-ip-field="size"]').value,'1024x1024');
  assert.equal(doc.querySelector('[data-ip-result]').textContent,'');
  doc.dispatchEvent(new dom.window.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
  assert.equal(doc.querySelector('[data-ip-dialog]'),null);
});

test('valid check exposes request then human confirmation, never automatic approval',async t=>{
  const dom=new JSDOM('<button id="trigger">准备创作</button>',{url:'http://localhost'});t.after(()=>dom.window.close());
  const doc=dom.window.document,calls=[];
  const pending={id:'j',status:'waiting_confirmation',request:{request_id:'r',brief:'<script>bad</script>',reference_file_id:'f',image_type:'main',size:'1024x1024',max_iterations:0,confirmed_facts:[]},attempts:[],
    approval:{version:1,expires_at:'2099-01-01T00:00:00Z',image_model:'test image',vision_model:'test vision',size:'1024x1024',max_image_calls:1,reference_sha256:'a'.repeat(64)}};
  const api={getSession:async()=>({user:{id:'u'}}),getImageCapabilities:async()=>({approval_available:true,model:{id:'configured-default',request_model:'test image',configuration_revision:'revision'},types:{main:{sizes:['1024x1024']}}}),
    prepareImage:async body=>({valid:true,issues:[],execution_ready:false,normalized:{...body,references:[{file_id:'f',role:'product'}]},model:{configuration_revision:'revision'}}),
    createImageJob:async body=>{calls.push(['create',body]);return pending},approveImageJob:async(id,body)=>{calls.push(['approve',id,body]);return{...pending,status:'queued'}}};
  const dispose=openImagePreparation(doc,{api,draft:'cup',parameters:{groups:{main:{width:1024,height:1024}},overrides:{}},attachments:[],anchor:doc.querySelector('button')});t.after(dispose);
  await tick();doc.querySelector('[data-ip-action="check"]').click();await tick();assert.deepEqual(calls,[]);
  const submit=doc.querySelector('[data-ip-action="request"]');assert.equal(submit.hidden,false);assert.equal(submit.disabled,false);
  const brief=doc.querySelector('[data-ip-field="brief"]');brief.value='new';brief.dispatchEvent(new dom.window.Event('input',{bubbles:true}));
  assert.equal(submit.disabled,true);doc.querySelector('[data-ip-action="check"]').click();await tick();submit.click();await tick();
  assert.equal(calls.length,1);assert.equal(doc.querySelector('[data-ip-fields]').disabled,true);
  assert.match(doc.querySelector('[data-ip-job]').textContent,/最多.*1.*次/);assert.equal(doc.querySelector('[data-ip-job] script'),null);
  assert.equal(doc.querySelector('[data-ip-action="approve"]').hidden,false);
  doc.querySelector('[data-ip-action="approve"]').click();await tick();
  assert.deepEqual(calls[1],['approve','j',{version:1}]);assert.equal(doc.querySelector('[data-ip-action="approve"]').hidden,true);
  assert.match(doc.querySelector('[data-ip-job]').textContent,/已排队/);
});



