from contextlib import asynccontextmanager
from pathlib import Path
import io
import re
from urllib.parse import urlsplit
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Query, Request as HTTPRequest, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from .compiler import ROOT,catalog,compile_design
from .config import Settings
from .contracts import Request,Approval,Accept,PolishRequest,Handoff
from .copy import explain
from .store import Store,Conflict
from .engine import Engine
from .providers import Providers


def _hostname(value):
    """从 `Origin` 或 `Host` 里取出**主机名**（丢掉端口与协议、统一小写）。

    两种入参都要能吃下：
      * `Origin` 是**完整 URL**（`http://8.163.59.118:8080`）；
      * `Host` 是**裸主机**（`8.163.59.118:8080` 或 `8.163.59.118`）。
    所以先看有没有 `://`，没有就补一个 `//` 再交给 `urlsplit` ——
    早先的写法对完整 URL 会解析出 `http`（协议当成主机名），
    结果两边永远不等、**等于没修**（这条是被测试抓出来的）。
    用 `urlsplit` 而不是 `split(':')`，因为 IPv6 字面量形如 `[::1]:8080`，按冒号切会切坏。
    """
    raw = (value or '').strip()
    if '://' not in raw:
        raw = '//' + raw
    return (urlsplit(raw).hostname or '').lower()


def create_app(data_dir=None,settings=None,provider_factory=None):
    settings=settings or Settings.load();store=Store(data_dir or ROOT/'data')
    @asynccontextmanager
    async def lifespan(app):
        store.recover();yield
    app=FastAPI(title='电商创作台',lifespan=lifespan)
    engine=Engine(store,provider_factory or (lambda:Providers(settings)))
    app.state.store=store;app.state.engine=engine
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS handoffs(id TEXT PRIMARY KEY,body TEXT NOT NULL)')

    @app.post('/api/handoffs')
    def import_draft(payload:Handoff):
        import json
        from uuid import uuid4
        for ref in payload.references:
            f=store.file(ref.file_id)
            if not f or f['kind']!='upload':raise HTTPException(422,'导入参考图不存在')
        from .handoff_planner import plan_handoff
        try:
            planned=plan_handoff(payload,settings,provider_factory or (lambda:Providers(settings)))
        except ValueError as error:
            raise HTTPException(422,'制作配置未能通过校验，请说明画幅、文案或场景要求后重试。') from error
        except Exception as error:
            import logging
            logging.getLogger(__name__).warning('handoff_planning_failed error_type=%s status=%s',type(error).__name__,getattr(error,'status_code',None))
            raise HTTPException(502,'需求规划暂未完成，资料已保留，请稍后重试。') from error
        ident=uuid4().hex
        with store.connect() as db:
            db.execute('INSERT INTO handoffs VALUES(?,?)',(ident,json.dumps(planned)))
        return {'id':ident,'planning':planned['planning']}

    @app.get('/api/handoffs/{ident}')
    def read_draft(ident:str):
        import json
        with store.connect() as db:
            row=db.execute('SELECT body FROM handoffs WHERE id=?',(ident,)).fetchone()
        if not row:raise HTTPException(404,'导入草稿不存在')
        result=json.loads(row[0])
        result['references']=[{**r,'url':store.file(r['file_id'])['url'],'name':store.file(r['file_id'])['name']} for r in result['references']]
        return result

    @app.middleware('http')
    async def local_guard(request,call_next):
        # 并入工作台时的改动：**删掉了原来的"只许本机"判据**
        # （原版 `if host not in ('127.0.0.1','localhost','testserver'): 403`）。
        #
        # 为什么可以删：那道闸是给"独立部署、单操作员"用的；现在这个应用是**挂在工作台
        # apps 内部**（`/studio`），请求会先经过工作台的会话中间件 —— 换句话说，
        # 它拿到了比"只许本机"更合适的一道门：**必须登录**。
        # 保留原来那道反而会坏：客户从公网进来 Host 是服务器 IP，一律 403。
        # 下面这条 CSRF 判据（非 GET 要求 Origin 与 Host 同源）**照旧保留** —— 它和登录是两件事。
        #
        # 但**比法要改**（2026-09-16 用户实测："拒绝跨站写入"）：原来比的是
        # `urlsplit(origin).netloc != request.headers['host']`，而这一版是挂在 nginx 后面
        # 反代的，nginx 传的是 `Host $host` —— **`$host` 不含端口**，于是应用看到
        # `8.163.59.118`，浏览器发的 Origin 却是 `http://8.163.59.118:8080`，
        # 两边永远不等 → **每一次浏览器 POST 都被判成跨站**（实测：不带 Origin 通过、
        # 带 Origin 403）。CSRF 说的是"跨**站**"，同主机不同端口不是另一个站，
        # 而且本应用只跑在这台主机上，所以这里**只比主机名、丢掉端口**。
        # （另一条路是让 nginx 传 `$http_host`，但那牵动整个工作台入口，不明智。）
        if request.method not in ('GET','HEAD','OPTIONS'):
            origin=request.headers.get('origin')
            if origin and _hostname(origin)!=_hostname(request.headers.get('host')):
                return JSONResponse({'detail':'拒绝跨站写入'},status_code=403)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        if request.url.path.startswith('/api/'):response.headers['Cache-Control']='no-store'
        return response

    def job_or_404(ident):
        result=store.get(ident)
        if not result:raise HTTPException(404,'任务不存在')
        return result

    @app.get('/api/catalog')
    def get_catalog():
        return {**catalog(),'models':settings.models(),'planning_ready':bool(settings.vision_key),'scope':'本机独立工作台','examples':[
            dict(id='infographic',name='把可爱，挂在日常',subtitle='商品卖点 · 1:1',image='examples/pig-infographic.png',template_id='infographic',skill_id='main-image',size='1024x1024',brief='做一张奶油粉色调的商品卖点信息图。左侧展示完整商品，右侧以可见细节提炼四组卖点，简洁清晰。',model='gpt-image-2.5'),
            dict(id='cloud',name='今天，允许自己猪一会儿',subtitle='创意社媒 · 4:5',image='examples/pig-cloud.png',template_id='creative-concept',skill_id='social-post',size='1440x1800',brief='以“今天，允许自己猪一会儿”为主题，制作小猪公仔趴在悬浮云朵上的梦幻生活方式海报。奶油白和浅天空蓝，保留商品外观。',model='gpt-image-2.5')]}

    @app.post('/api/copy/derive')
    def derive_copy_route(payload:PolishRequest):
        """这次会怎么处理画面文字 —— **只读回显，不调用模型、不花钱**。

        原来这里是 `/api/copy/draft`（调模型拟文案，给「画面文案」弹窗用）。
        2026-09-16 用户定：画面文案功能冗余，应该在写需求时就完成。
        于是文案改为**从需求推导**（`copy.derive_copy`），这个接口只剩
        "把推导结果摊开给用户看"的作用 —— 自动识别最怕变成黑箱，所以凭据一起给出来。
        """
        return explain(payload.brief)

    @app.post('/api/prompt/polish')
    def polish_prompt(payload:PolishRequest):
        if not payload.brief.strip():raise HTTPException(422,'请先填写需求')
        if not settings.vision_key:raise HTTPException(503,'文字模型尚未配置')
        # 参考图是可选的。带着图润色才可能"贴合"这件商品；图不存在就直接说清楚，
        # 不要静默降级成纯文字 —— 那样用户以为在看图，其实没有。
        refs=[]
        for ref in payload.references:
            f=store.file(ref.file_id)
            if not f or f['kind']!='upload':raise HTTPException(422,'参考图不存在，请重新选择后再润色')
            refs.append(store.file_path(ref.file_id))
        try:
            provider=provider_factory() if provider_factory else Providers(settings)
            text=provider.polish(payload.brief.strip(),refs)
            # 出口兜底：把"用户没写、润色却加了"的画面用词一并交出去（**只报告，不改写**）。
            # 这样它就不是悄悄塞进提示词，而是看得见的一条信息。
            unrequested=getattr(provider,'last_unrequested',None)
            if unrequested:
                import logging
                from .phrasing import summarise
                logging.getLogger(__name__).warning(
                    'prompt_polish_added_unrequested groups=%s',summarise(unrequested))
            return {'prompt':text,'unrequested':unrequested or [],
                    'references':len(refs)}
        except Exception as error:
            import logging
            from openai import RateLimitError
            if isinstance(error,RateLimitError) and error.code=='SetLimitExceeded':
                logging.getLogger(__name__).warning('prompt_polish_failed reason=inference_limit status=429')
                raise HTTPException(429,'文字模型已达到账号设置的推理限额，服务商已暂停调用。请到火山方舟「模型开通」页检查该模型的「安心体验模式」限额；调整前请确认费用范围。原文已保留，未自动重试。') from None
            logging.getLogger(__name__).warning('prompt_polish_failed error_type=%s',type(error).__name__)
            raise HTTPException(502,'润色暂未完成，原文已保留，请稍后手动重试') from None

    @app.post('/api/files')
    async def upload(file:UploadFile=File(...)):
        raw=await file.read(25*1024*1024+1);await file.close()
        if len(raw)>25*1024*1024:raise HTTPException(413,'单张图片不能超过25MB')
        try:return store.add_file(raw,file.filename or '商品图')
        except Exception:raise HTTPException(422,'图片无法读取，请使用有效JPG、PNG或WebP')

    @app.get('/api/files/{ident}')
    def file_content(ident:str,download:bool=False):
        f=store.file(ident)
        if not f:raise HTTPException(404,'文件不存在')
        mime={'.jpg':'image/jpeg','.png':'image/png','.webp':'image/webp'}[f['suffix']]
        return FileResponse(store.file_path(ident),media_type=mime,filename=f['name'] if download else None)

    @app.post('/api/jobs')
    def prepare(payload:Request):
        from .preflight import check_conflicts
        try:check_conflicts(payload.model_dump())
        except ValueError as error:raise HTTPException(422,str(error)) from None
        models={x['id']:x for x in settings.models()};model=models[payload.model_id]
        if payload.size not in model['sizes']:raise HTTPException(422,'所选模型不支持此尺寸')
        if not model['ready']:raise HTTPException(503,'此模型尚未配置')
        if (payload.ai_plan or payload.auto_review) and not settings.vision_key:raise HTTPException(503,'设计分析服务未配置，请关闭AI策划与自动检查')
        if len(payload.references)+(1 if payload.parent_id or payload.max_iterations else 0)>model['max_references']:raise HTTPException(422,'修改时需要预留一张候选图位置，请最多使用3张原始参考图')
        for ref in payload.references:
            f=store.file(ref.file_id)
            if not f or f['kind']!='upload':raise HTTPException(422,'参考图片不存在或不是上传素材')
        try:
            compiled=compile_design(payload.model_dump())
            if payload.parent_id:
                parent=job_or_404(payload.parent_id)
                if payload.parent_output_id not in {o['id'] for o in parent['outputs']}:raise ValueError('修改目标不是原任务结果')
                # 旧任务记录里可能留着已删除的字段（copy_mode/copy_text），
                # Request 是 extra=forbid 的 → 直接 validate 会炸。按现有字段过滤后再读。
                legacy={k:v for k,v in parent['request'].items() if k in Request.model_fields}
                if payload.references!=Request.model_validate(legacy).references:raise ValueError('修改版本必须沿用原参考图，换商品请新建创作')
                # An edit is a version of the original design, not a silent template switch.
                # 文案（copy_mode/copy_text）不在这里比：它已由需求推导，客户端不再传，
                # 而旧任务记录里还留着老值，比它必然误报。
                for key in ('template_id','skill_id','asset_type','model_id','size'):
                    if getattr(payload,key)!=parent['request'][key]:raise ValueError('修改版本应保留原模板、技能、模型、尺寸与文案设置')
                compiled={**parent['compiled'],'edit_instruction':payload.edit_instruction}
            return store.create(payload.model_dump(),compiled,settings.revision())
        except Conflict as e:raise HTTPException(409,str(e))
        except ValueError as e:raise HTTPException(422,str(e))

    @app.get('/api/jobs')
    def history(limit:int=Query(40,ge=1,le=80),cursor:int|None=Query(None,ge=1),request_id:str|None=Query(None,max_length=100)):
        return store.page(limit,cursor,request_id)

    @app.get('/api/jobs/{ident}')
    def get_job(ident):return job_or_404(ident)

    @app.delete('/api/jobs/{ident}')
    def delete_job(ident:str):
        job_or_404(ident)
        try:store.delete(ident)
        except Conflict as e:raise HTTPException(409,str(e))
        return {'deleted':True,'id':ident}

    @app.post('/api/jobs/{ident}/approve')
    def approve(ident:str,payload:Approval,background:BackgroundTasks):
        from .preflight import check_conflicts
        existing=job_or_404(ident)
        try:check_conflicts(existing['request'])
        except ValueError as error:raise HTTPException(422,str(error)) from None
        try:job=store.claim(ident,payload.revision,settings.revision())
        except Conflict as e:raise HTTPException(409,str(e))
        background.add_task(engine.run,ident);return job

    @app.post('/api/jobs/{ident}/accept')
    def accept(ident:str,payload:Accept):
        job_or_404(ident)
        try:return store.accept(ident,payload.revision,payload.output_id)
        except Conflict as e:raise HTTPException(409,str(e))
        except ValueError as e:raise HTTPException(422,str(e))

    @app.get('/api/jobs/{ident}/prompt')
    def prompt_download(ident):
        j=job_or_404(ident)
        from fastapi.responses import Response
        return Response(j.get('final_prompt') or j['compiled']['prompt'],media_type='text/plain; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="prompt-{ident[:8]}.txt"'})

    # 并入工作台时的改动：**原版前端产物与示例图不再散在创作台自己的目录里**，
    # 而是放在工作台仓库内 `studio-frontend/`（源码）与其 `dist/`（构建产物）。
    # 注意**不能**用 `ROOT/'dist'` —— 那是工作台自己 SPA 的产物目录，会被串到。
    static_dir = ROOT / 'studio-frontend' / 'dist'
    public_dir = ROOT / 'studio-frontend' / 'public'
    if (public_dir/'examples').exists():app.mount('/examples',StaticFiles(directory=public_dir/'examples'),name='examples')
    if (static_dir/'assets').exists():app.mount('/assets',StaticFiles(directory=static_dir/'assets'),name='assets')
    @app.get('/')
    def index():
        if not (static_dir/'index.html').exists():raise HTTPException(503,'前端尚未构建：cd studio-frontend && npm run build')
        # **不让缓存**：这个 HTML 指向带哈希的资源名，一旦浏览器缓存了旧的那份，
        # 换版本后它还会去要已经不存在的旧包 —— 表现成"白屏"，而且刷新一次也未必好。
        # 实测踩过一次（2026-09-16：客户打开 /#/creative-studio 白屏）。
        return FileResponse(static_dir/'index.html',headers={'Cache-Control':'no-store'})
    return app
