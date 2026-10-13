from concurrent.futures import ThreadPoolExecutor
import os
from io import BytesIO
from hashlib import sha256
from datetime import datetime, timezone, timedelta
from typing import Annotated
from PIL import Image
from fastapi import APIRouter, HTTPException, Query, Request
from app.api.files import get_file_or_404
from app.domain.enums import FileStatus
from app.services.file_store import FileStore, FileStoreError
from app.services.ecommerce_generation.contracts import JobRequest, ApprovalRequest, CandidateReviewRequest
from app.services.ecommerce_generation.store import JobStore, Conflict, InvalidCursor
from app.services.ecommerce_generation.provider import Providers
from app.services.ecommerce_generation.engine import Engine
from app.services.ecommerce_generation.preparation import Preparation, capabilities, prepare, configuration_revision
from app.api.conversations import get_conversation_or_404
from app.services.ecommerce_generation.model_options import select_settings, catalog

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
            'vision_model':settings.ecommerce_vision_model,'image_types':['main','detail','sku'],'image_models':catalog(settings)}


def public(job):
    result={k:v for k,v in job.items() if k!='owner'}
    attempts=[]
    for item in job.get('attempts',[]):
        entry=dict(item);file_id=item['file_id']
        entry.setdefault('human_review','pending')
        entry.update(preview_url=f'/api/files/{file_id}/content?inline=true',download_url=f'/api/files/{file_id}/content')
        attempts.append(entry)
    result['attempts']=attempts
    result['result']=attempts[job['selected']] if job['selected'] is not None else None
    result['review_revision']=job.get('review_revision',1)
    result['accepted_file_id']=job.get('accepted_file_id')
    result['review_history']=job.get('review_history',[])
    result['notice']='completed 表示自动质检通过，不代表人工验收。needs_review 或失败时请检查候选结果。'
    if job['request'].get('generation_mode','reference')=='text':
        result['notice']='纯文生图仅为概念素材，不能证明真实商品外观或参数。'+result['notice']
    return result


def summary(job):
    saved_request=job['request']
    image_type=saved_request['image_type']
    return {
        'id':job['id'],
        'request_id':saved_request['request_id'],
        'brief':saved_request['brief'][:200],
        'status':job['status'],
        'image_type':image_type,
        'generation_mode':saved_request.get('generation_mode','reference'),
        'size':saved_request.get('size') or ('1440x3120' if image_type=='detail' else '1024x1024'),
        'conversation_id':saved_request.get('conversation_id'),
        'created_at':job['created_at'],
        'updated_at':job.get('updated_at',job['created_at']),
        'candidate_count':len(job.get('attempts') or []),
    }


@router.get('')
def list_jobs(
    request:Request,
    limit:Annotated[int,Query(ge=1,le=50)]=20,
    cursor:Annotated[str|None,Query(min_length=1,max_length=512)]=None,
):
    try:jobs,next_cursor=request.app.state.ecommerce_store.list_for_owner(request.state.user_id,limit,cursor)
    except InvalidCursor:raise HTTPException(400,'游标无效')
    return {'items':[summary(job) for job in jobs],'next_cursor':next_cursor}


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
        if JobRequest.model_validate(existing['request']).model_dump()!=payload.model_dump():raise HTTPException(409,'request_id 已被不同请求使用')
        return public(existing)
    settings=select_settings(settings,payload.model_id)
    cfg=configuration(settings)
    if not cfg['ready']:raise HTTPException(503,detail=cfg)
    revision=configuration_revision(settings)
    if payload.configuration_revision is not None and payload.configuration_revision!=revision:
        raise HTTPException(422,'执行配置已变化，请重新检查')
    if payload.conversation_id:
        with app.state.session_factory() as session:get_conversation_or_404(session,payload.conversation_id,owner)
    reference_sha256=None
    if payload.generation_mode=='reference':
        raw,_=reference_bytes(app,settings,owner,payload.reference_file_id)
        reference_sha256=sha256(raw).hexdigest()
    approval={'version':1,'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat(),
        'image_model':settings.ecommerce_image_model,'vision_model':settings.ecommerce_vision_model,
        'configuration_revision':revision,'size':payload.size,'reference_sha256':reference_sha256,
        'generation_mode':payload.generation_mode,
        'design_strategy':capabilities(settings)['design_strategies'][payload.image_type],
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
        nonlocal snapshot,settings
        if approve and job.get('request',{}).get('conversation_id'):
            raise HTTPException(409,'聊天旧生图入口已停用，请将图片和需求交给电商工作台重新核对。历史结果仍可查看。')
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
        settings=select_settings(settings,job['request'].get('model_id','configured-default'))
        cfg=configuration(settings)
        if not cfg['ready']:raise HTTPException(503,detail=cfg)
        if configuration_revision(settings)!=approval['configuration_revision']:raise HTTPException(409,'执行配置已变化，请重新检查')
        saved_request=JobRequest.model_validate(job['request'])
        if saved_request.generation_mode=='reference':
            try:raw,suffix=reference_bytes(app,settings,owner,saved_request.reference_file_id)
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


@router.post('/{ident}/candidates/{file_id}/review')
def review_candidate(ident:str,file_id:str,payload:CandidateReviewRequest,request:Request):
    app=request.app;owner=request.state.user_id
    job=app.state.ecommerce_store.get(ident,owner)
    if job is None:raise HTTPException(404,'任务不存在')
    terminal={'completed','needs_review','interrupted','failed_or_uncertain'}
    if job.get('status') not in terminal:raise HTTPException(409,'任务尚未结束，不能人工审核候选图')
    if not any(item.get('file_id')==file_id for item in job.get('attempts',[]) if isinstance(item,dict)):
        raise HTTPException(404,'候选图不存在')
    with app.state.session_factory() as session:
        item=get_file_or_404(session,file_id,owner)
        if item.status!=FileStatus.READY:raise HTTPException(404,'候选图不存在')
        try:FileStore(app.state.settings,session).resolve(item)
        except FileStoreError:raise HTTPException(404,'候选图不存在')
    def transition(current):
        if current.get('status') not in terminal:raise HTTPException(409,'任务尚未结束，不能人工审核候选图')
        attempts=current.get('attempts',[])
        candidates=[item for item in attempts if isinstance(item,dict) and item.get('file_id')==file_id]
        if not candidates:raise HTTPException(404,'候选图不存在')
        revision=current.get('review_revision',1)
        if payload.version!=revision:raise HTTPException(409,'审核版本已变化，请重新读取任务')
        if payload.decision=='accepted':
            for attempt in attempts:
                if not isinstance(attempt,dict):continue
                if attempt.get('file_id')==file_id:attempt['human_review']='accepted'
                elif attempt.get('human_review','pending')=='accepted':attempt['human_review']='superseded'
            current['accepted_file_id']=file_id
        else:
            for candidate in candidates:candidate['human_review']='rejected'
            if current.get('accepted_file_id')==file_id:current['accepted_file_id']=None
        revision+=1;now=datetime.now(timezone.utc).isoformat()
        current['review_revision']=revision
        current.setdefault('review_history',[]).append({'actor_id':owner,'file_id':file_id,
            'decision':payload.decision,'at':now,'revision':revision})
        return True
    saved,_=app.state.ecommerce_store.decide(ident,owner,transition)
    if saved is None:raise HTTPException(404,'任务不存在')
    return public(saved)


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
