import React,{useEffect,useRef,useState} from 'react';
import {Trash2,ArrowLeft,Sparkles,ArrowUpRight,Plus,ImagePlus,SlidersHorizontal,Check,ChevronDown,ChevronRight,ArrowRight,Upload,Clock3,Layers,Download,Maximize2,RefreshCw,X,Search,LoaderCircle,WandSparkles,Copy,PanelRightClose,PanelRightOpen,CheckCircle2,Leaf,AlertCircle,Undo2} from 'lucide-react';
import Dialog from './Dialog';
import BriefTools from './BriefTools';
import DerivedCopy from './DerivedCopy';
import JobTime from './JobTime';
import {useModalTransition} from './useModalTransition';
import {api,post,BASE} from './api';
import {activeStatuses,statusLabel,initialDraft,changeModel,useExample,editPayload,draftFromJob,sizeLabel,pickUsableModel} from './state';
// 跨目录复用工作台那一份，**不另存一份**（同 compiler.py 复用 skills/creative/ 的口径）：
// 这两个前端都在工作台仓库里，路径稳定，改一处两边同时生效。
import {newId} from '../../src/utils/uid';

const ACTIVE_KEY='creative-studio.active-job';
const PENDING_KEY='creative-studio.pending-request';
const choiceLabel=(list,id)=>id==='auto'?'自动推荐':list?.find(x=>x.id===id)?.label||id;
const dateLabel=s=>new Date(s).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});

export default function App(){
  const [catalog,setCatalog]=useState(null),[draft,setDraft]=useState(initialDraft),[job,setJob]=useState(null),[pending,setPending]=useState(null);
  const [history,setHistory]=useState([]),[busy,setBusy]=useState(false),[uploading,setUploading]=useState(false);
  const [modal,setModal,modalClosing]=useModalTransition();
  const [deleteTarget,setDeleteTarget]=useState(null),[deleting,setDeleting]=useState(null);
  const [handoffPlan,setHandoffPlan]=useState(null);
  const [skillsOpen,setSkillsOpen]=useState(false);
  // 布局照 runninghub 的应用详情页重排后新增：主区 tab（当前作品 / 设计库详情）
  // 与底部整宽的作品墙。参考页的角色映射：
  //   .ai-side        → 左侧参数栏（素材/需求/模板/技能/模型 + 生成）
  //   .cover-stage    → 主区预览舞台
  //   .ai-community   → 底部整宽「创作记录」作品墙
  const [pane,setPane]=useState('work');
  const wallRef=useRef(null);
  const [inputSession,setInputSession]=useState(0);
  const [historyCursor,setHistoryCursor]=useState(null);
  const [error,setError]=useState(''),[toast,setToast]=useState(''),[query,setQuery]=useState(''),[group,setGroup]=useState('全部');
  const [selectedOutput,setSelectedOutput]=useState(null),[compare,setCompare]=useState(false),[editText,setEditText]=useState(''),[sidebar,setSidebar]=useState(true),[pollPaused,setPollPaused]=useState(false);
  const input=useRef(null),alive=useRef(true),toastTimer=useRef(null),viewedJob=useRef(null);
  const running=activeStatuses.has(job?.status),locked=busy||uploading;
  const model=catalog?.models.find(m=>m.id===draft.model_id);
  const skill=catalog?.skills.find(s=>s.id===draft.skill_id);
  const selected=job?.outputs?.find(o=>o.id===selectedOutput)||job?.outputs?.find(o=>o.id===job.selected_output_id)||job?.outputs?.at(-1);
  const note=text=>{setToast(text);clearTimeout(toastTimer.current);toastTimer.current=setTimeout(()=>setToast(''),3500);};
  const loadHistory=async(more=false)=>{const data=await api('/jobs'+(more&&historyCursor?'?cursor='+historyCursor:''));if(alive.current){setHistory(h=>more?[...h,...data.items.filter(x=>!h.some(y=>x.id===y.id))]:data.items);setHistoryCursor(data.next_cursor);}return data.items;};
  const showJob=j=>{viewedJob.current=j.id;setJob(j);setHistory(h=>[j,...h.filter(x=>x.id!==j.id)]);setSelectedOutput(null);setCompare(false);setPollPaused(false);localStorage.setItem(ACTIVE_KEY,j.id);};
  const update=patch=>{setDraft(d=>({...d,...patch}));setPending(null);setError('');};
  useEffect(()=>{alive.current=true;Promise.all([api('/catalog'),api('/jobs')]).then(async([c,h])=>{
    if(!alive.current)return;setCatalog(c);setHistory(h.items);setHistoryCursor(h.next_cursor);setDraft(d=>({...d,ai_plan:c.planning_ready,...pickUsableModel(d,c.models)}));
    const imported=new URLSearchParams(window.location.search).get('handoff');
    if(imported){
      if(!/^[a-f0-9]{32}$/.test(imported))throw new Error('导入草稿编号无效');
      const incoming=await api('/handoffs/'+imported);
      if(!alive.current)return;
      const {planning,...recipe}=incoming;
      setDraft({...initialDraft(),...recipe,ai_plan:c.planning_ready});
      setHandoffPlan(planning||null);
      setJob(null);setPending(null);viewedJob.current=null;
      localStorage.removeItem(ACTIVE_KEY);localStorage.removeItem(PENDING_KEY);
      setToast('助手已准备好制作配置，可直接核对方案，也可以继续调整。');
      return;
    }
    const last=localStorage.getItem(ACTIVE_KEY),requestId=localStorage.getItem(PENDING_KEY);
    let found=h.items.find(j=>requestId&&j.request.request_id===requestId);
    if(!found&&requestId)found=(await api('/jobs?request_id='+encodeURIComponent(requestId))).items[0];
    if(!found&&last)found=await api('/jobs/'+last).catch(()=>null);
    if(found&&alive.current){showJob(found);setDraft(draftFromJob(found));if(found.status==='awaiting_approval')setPending(found);localStorage.removeItem(PENDING_KEY);}
  }).catch(e=>setError(e.message));return()=>{alive.current=false;clearTimeout(toastTimer.current);};},[]);
  useEffect(()=>{
    if(!job||!activeStatuses.has(job.status)||pollPaused)return;
    let cancelled=false,timer;
    async function poll(){if(document.hidden){timer=setTimeout(poll,2200);return;}try{const next=await api('/jobs/'+job.id);if(cancelled||viewedJob.current!==job.id)return;setJob(next);if(activeStatuses.has(next.status))timer=setTimeout(poll,2200);else loadHistory().catch(()=>{});}catch(e){if(!cancelled){setPollPaused(true);setError('状态查询中断，请刷新状态核对；不会重新生成。');}}}
    timer=setTimeout(poll,1000);return()=>{cancelled=true;clearTimeout(timer);};
  },[job?.id,job?.status,pollPaused]);

  const runningTasks=[...(job?[job]:[]),...history.filter(item=>item.id!==job?.id)].filter(item=>activeStatuses.has(item.status));
  const backgroundRunning=runningTasks.length;
  useEffect(()=>{
    if(!backgroundRunning)return;
    const timer=setInterval(()=>{if(!document.hidden)loadHistory().catch(()=>{});},5000);
    return()=>clearInterval(timer);
  },[backgroundRunning]);

  async function uploadFiles(files){
    if(locked)return;const list=Array.from(files);if(!list.length)return;
    if(list.length+draft.references.length>4){setError('每次最多4张参考图');return;}
    setUploading(true);setError('');
    const added=[];
    try{for(const file of list){const body=new FormData();body.append('file',file);const data=await api('/files',{method:'POST',body});added.push({file_id:data.id,role:'product',note:'',url:data.url,name:data.name});}}
    catch(e){setError(e.message);}finally{setDraft(d=>({...d,references:[...d.references,...added]}));setPending(null);setUploading(false);if(input.current)input.current.value='';}
  }
  const payload=()=>({...draft,references:draft.references.map(({file_id,role,note})=>({file_id,role,note}))});
  async function prepareRequest(data){
    // ★★ 2026-09-19 线上"点创作一直转圈、不出图"就是这段两处毛病叠加：
    //   ① `crypto.randomUUID()` 只在**安全上下文**存在。线上是
    //      `http://8.163.59.118:8080`（公网 IP、无 HTTPS）→ 不是安全上下文 →
    //      这个函数是 undefined，调用当场抛 TypeError。
    //      本机 `http://127.0.0.1:8131` 是 localhost，**算**安全上下文，所以本地永远正常。
    //      实测：线上 isSecureContext=false / randomUUID=undefined；本机 true / function。
    //   ② 取 id 这行原本写在 `try` **外面**，而 `setBusy(true)` 在它前面 ——
    //      异常一抛，`finally` 根本不执行，按钮**永久停在转圈**，
    //      界面上一个字都不显示，服务器**一条请求都收不到**（日志可证）。
    // 所以现在：取 id 用 `newId()`，并且**把它也放进 try 里**，
    // 保证任何异常都会被 catch 到、busy 一定会复位。
    setBusy(true);setError('');let request_id='';
    try{request_id=newId();localStorage.setItem(PENDING_KEY,request_id);
      const next=await post('/jobs',{...data,request_id});localStorage.removeItem(PENDING_KEY);setPending(next);showJob(next);setModal('approve');await loadHistory();}
    catch(e){setError(e.message);try{const list=await loadHistory();const found=request_id&&list.find(j=>j.request.request_id===request_id);if(found){showJob(found);setPending(found);setModal('approve');localStorage.removeItem(PENDING_KEY);}}catch{setError('请求结果暂不明确，请先刷新任务记录核对，避免重复提交。');}}
    finally{setBusy(false);}
  }
  async function approve(){
    if(!pending)return;setBusy(true);setError('');
    try{const next=await post('/jobs/'+pending.id+'/approve',{revision:pending.revision});showJob(next);setPending(null);setModal(null);}
    catch(e){setError(e.message);try{const current=await api('/jobs/'+pending.id);showJob(current);if(current.status!=='awaiting_approval'){setPending(null);setModal(null);}else setPending(current);}catch{setPollPaused(true);}}
    finally{setBusy(false);}
  }
  async function refresh(){try{if(job){const j=await api('/jobs/'+job.id);if(viewedJob.current===j.id){setJob(j);setPollPaused(false);if(j.status==='awaiting_approval')setPending(j);}}await loadHistory();setError('');}catch(e){setError(e.message);}}
  async function accept(){setBusy(true);try{const result=await post('/jobs/'+job.id+'/accept',{revision:job.revision,output_id:selected.id});setJob(result);note('已采用这个版本');loadHistory();}catch(e){setError(e.message);}finally{setBusy(false);}}
  async function deleteRecord(item){
    if(deleting)return;setDeleting(item.id);
    try{
      await api('/jobs/'+item.id,{method:'DELETE'});
      setHistory(rows=>rows.filter(row=>row.id!==item.id));setDeleteTarget(null);
      if(viewedJob.current===item.id)reset();
      if(localStorage.getItem(ACTIVE_KEY)===item.id)localStorage.removeItem(ACTIVE_KEY);
      if(localStorage.getItem(PENDING_KEY)===item.request.request_id)localStorage.removeItem(PENDING_KEY);
      note('已删除这条创作记录');await loadHistory();
    }catch(e){setError(e.message);}finally{setDeleting(null);}
  }
  function reset(){if(locked)return;setHandoffPlan(null);setInputSession(v=>v+1);viewedJob.current=null;setDraft({...initialDraft(),ai_plan:catalog?.planning_ready||false});setJob(null);setPending(null);setSelectedOutput(null);setCompare(false);setError('');localStorage.removeItem(ACTIVE_KEY);localStorage.removeItem(PENDING_KEY);}
  function example(item){if(locked)return;setDraft(d=>useExample(d,item));setPending(null);setModal(null);note('已选好模板与技能，请上传你的商品图');}
  function restore(item){if(locked)return;setInputSession(v=>v+1);showJob(item);setDraft(draftFromJob(item));setPending(item.status==='awaiting_approval'?item:null);setModal(null);setEditText('');}

  return <div className="app-shell" data-modal-closing={modalClosing}>
    <header className="topbar"><a className="brand" href="http://127.0.0.1:8131/#/dashboard" aria-label="返回主界面"><span className="brand-symbol"><ArrowLeft size={21}/></span><strong>返回主界面<span>电商创作台</span></strong></a><nav><button className="nav-active" onClick={()=>setModal(null)}>创作台</button><button onClick={()=>{setQuery('');setGroup('全部');setModal('templates');}}>模板库 <span>25</span></button><button onClick={()=>{loadHistory().catch(e=>setError(e.message));wallRef.current?.scrollIntoView({behavior:'smooth',block:'start'});}}>创作记录</button></nav><div className="top-right">{backgroundRunning>0&&<button className="background-jobs" onClick={()=>{loadHistory().catch(()=>{});wallRef.current?.scrollIntoView({behavior:'smooth',block:'start'});}}><LoaderCircle className="spin" size={14}/>{backgroundRunning} 项正在生成</button>}<button className="quiet new-button" onClick={reset} disabled={locked}><Plus size={16}/>新创作</button></div></header>
    {error&&<div role="alert" className="error-banner"><AlertCircle size={17}/><span>{error}</span><button onClick={()=>setError('')} aria-label="关闭错误"><X size={16}/></button></div>}
    {!catalog?<div className="boot"><LoaderCircle className="spin"/>正在连接工作台…{error&&<button onClick={()=>window.location.reload()}>重新连接</button>}</div>:<><main className={`studio-grid ${sidebar?'':'collapsed'}`}>
      <aside className="input-panel"><div className="panel-title"><div><span className="eyebrow">YOUR IDEA, MADE VISIBLE</span><h1>从一张商品图开始</h1></div></div>
        <fieldset disabled={locked}>
          <div className="section-label"><strong>商品素材</strong><span>{draft.references.length} / 4</span></div>
          <div className={`drop-zone ${uploading?'uploading':''} ${draft.references.length?'has-references':''}`} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();uploadFiles(e.dataTransfer.files);}}><button type="button" onClick={()=>input.current?.click()} aria-label="上传商品图片">{uploading?<LoaderCircle className="spin" size={24}/>:<Upload size={23}/>}<b>{uploading?'正在上传…':draft.references.length?'继续添加商品图片':'点击或拖入商品图片'}</b><span>添加多个角度，保留更多细节</span><small>JPG / PNG / WebP · 每张最多25MB</small></button><input ref={input} type="file" accept="image/jpeg,image/png,image/webp" multiple hidden onChange={e=>uploadFiles(e.target.files)}/>
          {!!draft.references.length&&<div className="reference-grid">{draft.references.map((r,i)=><div className="reference" key={r.file_id}><div className="ref-image"><img src={r.url||`${BASE}/api/files/`+r.file_id} alt={`参考图 ${i+1}`}/><span>{i+1}</span><button aria-label={`移除参考图 ${i+1}`} onClick={()=>update({references:draft.references.filter(x=>x.file_id!==r.file_id)})}><X size={13}/></button></div><select aria-label={`参考图 ${i+1} 角色`} value={r.role} onChange={e=>update({references:draft.references.map(x=>x===r?{...r,role:e.target.value}:x)})}><option value="product">商品实拍</option><option value="style">风格参考</option><option value="model">模特参考</option></select><input aria-label={`参考图 ${i+1} 说明`} placeholder="正面 / 侧面…" maxLength={180} value={r.note} onChange={e=>update({references:draft.references.map(x=>x===r?{...r,note:e.target.value}:x)})}/></div>)}</div>}
          </div>
          <label className="field-label" htmlFor="brief"><span>你想做一张什么图？</span><span className="optional">必填</span></label>
          <BriefTools key={(job?.id||'new')+':'+inputSession} value={draft.brief} onChange={brief=>update({brief})} disabled={locked} planningReady={catalog.planning_ready} references={draft.references}><textarea id="brief" className="brief" maxLength={3000} rows={5} value={draft.brief} onChange={e=>update({brief:e.target.value})} placeholder="比如：让这只小猪躺在云朵上，做一张温柔、有松弛感的创意海报。"/></BriefTools>
          <p className="field-help">说说想法就好，商品名称和卖点都可以选填。要在画面上出现的文字，直接写在需求里（例如：下面写“限时特惠”）——引号里的内容会被逐字呈现。</p>
          <DerivedCopy brief={draft.brief}/>
          {handoffPlan&&<section className="assistant-recipe" aria-label="助手制作方案"><strong>助手已准备好初始方案</strong><p>{handoffPlan.summary}</p>{!draft.references.some(r=>r.role==='product')&&handoffPlan.missing?.map(text=><p key={text}>{text}</p>)}<small>下方选项已填好，可直接调整；生成前会再次核对。</small></section>}
          <div className="small-tip"><Leaf size={15}/><span>真实商品细节，是好创意的起点。</span></div>
        </fieldset>
      <section className="option-stack" aria-label="制作选项"><div className="options-heading"><SlidersHorizontal size={17}/><h2>制作选项</h2><span>单张创作</span></div><fieldset disabled={locked}>
        <div className="option-section"><div className="step-title"><span>01</span><h3>选择场景模板</h3></div><button className="template-selector" aria-label="选择场景模板" aria-haspopup="dialog" aria-expanded={modal==='templates'} onClick={()=>{setQuery('');setGroup('全部');setModal('templates');}}><div className="template-icon"><ImagePlus size={22}/></div><div><strong>{choiceLabel(catalog.templates,draft.template_id)}</strong><small>{draft.template_id==='auto'?'根据你的需求推荐场景':'已选场景 · 点击更换'}</small></div><ChevronRight size={17}/></button></div>
        <div className="option-section"><div className="step-title"><span>02</span><h3>搭配设计技能</h3></div><button className="template-selector skill-selector" aria-label="搭配设计技能" aria-expanded={skillsOpen} aria-controls="design-skill-options" onClick={()=>setSkillsOpen(v=>!v)}><div className="template-icon"><WandSparkles size={22}/></div><div><strong>{choiceLabel(catalog.skills,draft.skill_id)}</strong><small>{draft.skill_id==='auto'?'让模板找到合适的表达':(skill?.subtypes.find(x=>x.id===draft.asset_type)?.label||'已选技能 · 点击更换')}</small></div><ChevronDown size={17} style={{transform:skillsOpen?'rotate(180deg)':undefined}}/></button>{skillsOpen&&<div id="design-skill-options" className="skill-options-expanded"><div className="skill-list"><button className={`skill-option ${draft.skill_id==='auto'?'active':''}`} onClick={()=>{update({skill_id:'auto',asset_type:'auto'});setSkillsOpen(false);}}><span className="skill-radio">{draft.skill_id==='auto'&&<Check size={11}/>}</span><div><strong>自动推荐</strong><small>让模板找到合适的表达</small></div><Sparkles size={15}/></button>{catalog.skills.map(s=><button className={`skill-option ${draft.skill_id===s.id?'active':''}`} key={s.id} onClick={()=>{update({skill_id:s.id,asset_type:'auto'});setSkillsOpen(false);}}><span className="skill-radio">{draft.skill_id===s.id&&<Check size={11}/>}</span><div><strong>{s.label}</strong><small>{s.description}</small></div></button>)}</div>{skill&&<label className="subtype-label">画面类型<select aria-label="画面类型" value={draft.asset_type} onChange={e=>{update({asset_type:e.target.value});setSkillsOpen(false);}}><option value="auto">根据模板选择</option>{skill.subtypes.map(x=><option value={x.id} key={x.id}>{x.label}</option>)}</select></label>}</div>}</div>
        <div className="option-section"><div className="step-title"><span>03</span><h3>模型与画幅</h3></div><select className="model-select" aria-label="生图模型" value={draft.model_id} onChange={e=>{setDraft(d=>changeModel(d,catalog.models.find(m=>m.id===e.target.value)));setPending(null);}}>{catalog.models.map(m=><option value={m.id} key={m.id} disabled={!m.ready}>{m.label}{!m.ready?' · 未配置':''}</option>)}</select><div className="size-options">{model?.sizes.map(s=><button key={s} className={draft.size===s?'active':''} onClick={()=>update({size:s})}><span className={'aspect-icon '+(s==='1440x1800'?'portrait':s==='1440x3120'?'tall':'')}/><span>{sizeLabel(s)}</span></button>)}</div><small className="size-note">{draft.size?draft.size.replace('x',' × ')+' px':'请选择当前模型支持的画幅'}{draft.size&&!model?.verified_sizes.includes(draft.size)?' · 尚未在本工作台实拍验证':''}</small></div>
        <details className="advanced"><summary>更多制作选项<ChevronDown size={14}/></summary><label className="toggle-row"><span><b>AI 策划</b><small>看图提炼细节，拟定构图与文案</small></span><input type="checkbox" disabled={!catalog.planning_ready} checked={draft.ai_plan} onChange={e=>update({ai_plan:e.target.checked})}/></label><label className="toggle-row"><span><b>生成后检查</b><small>检查商品和文字，可能增加调用</small></span><input type="checkbox" disabled={!catalog.planning_ready} checked={draft.auto_review} onChange={e=>update({auto_review:e.target.checked,max_iterations:0})}/></label>{draft.auto_review&&<label className="subtype-label">自动修正上限<select aria-label="自动修正上限" value={draft.max_iterations} onChange={e=>update({max_iterations:Number(e.target.value)})}><option value={0}>仅检查，不自动修正</option><option value={1}>最多修正1次</option><option value={2}>最多修正2次</option></select></label>}</details>
      </fieldset></section><div className="generate-footer"><div><span>本次生成</span><strong>1 张图片</strong></div><button className="primary generate-button" disabled={locked||!draft.brief.trim()||!draft.size||!model?.ready} onClick={()=>pending?setModal('approve'):prepareRequest(payload())}>{busy?<LoaderCircle className="spin" size={18}/>:<Sparkles size={18}/>} {pending?'核对并生成':running?'准备下一张':'准备创作'}<ArrowRight size={18}/></button><small>先核对制作摘要，再确认调用模型</small></div>
        <div className="input-footer"><span><i/>素材仅保存在本机</span><small>生成时将发送给所选模型服务</small></div>
      </aside>

      <section className="canvas-panel"><div className="canvas-tabs" role="tablist" aria-label="创作台视图"><button role="tab" aria-selected={pane==='work'} className={pane==='work'?'active':''} onClick={()=>setPane('work')}>当前作品</button><button role="tab" aria-selected={pane==='library'} className={pane==='library'?'active':''} onClick={()=>setPane('library')}>设计库详情</button></div><div className="canvas-toolbar"><div><span className="canvas-dot"/>{job?'创作画布':'灵感画布'}{job&&<span className="status-tag">{statusLabel[job.status]}</span>}<JobTime job={job}/></div><div><button className="icon-button" onClick={refresh} aria-label="刷新任务状态"><RefreshCw size={16}/></button><button className="icon-button" onClick={()=>setSidebar(v=>!v)} aria-label={sidebar?'收起制作选项':'展开制作选项'}>{sidebar?<PanelRightClose size={17}/>:<PanelRightOpen size={17}/>}</button></div></div>
        {pane==='work'?<div className={`canvas-content ${selected?'has-output':''}`}>
          {runningTasks.length>0&&<section className="running-task-board" aria-label="运行中的任务"><header><h2>运行中的任务</h2><span>{runningTasks.length} 项</span></header><div className="running-task-list">{runningTasks.map(task=><button key={task.id} className={`running-task-card ${job?.id===task.id?'is-current':''}`} disabled={busy||uploading} onClick={()=>{showJob(task);setEditText('');}} aria-label={'查看运行任务：'+task.request.brief}><div className="running-task-thumb">{task.request.references[0]?<img src={`${BASE}/api/files/`+task.request.references[0].file_id} alt="任务商品图"/>:<ImagePlus size={25}/>}</div><div className="running-task-copy"><strong>{task.request.brief}</strong><span>{choiceLabel(catalog.templates,task.compiled.selection.template_id)} · {choiceLabel(catalog.skills,task.compiled.selection.skill_id)}</span><div><span className="running-stage"><LoaderCircle className="spin" size={13}/>{statusLabel[task.status]}</span><JobTime job={task}/></div></div><ChevronRight size={17}/></button>)}</div><p>任务在后台继续运行，可点击查看；两侧可继续准备新的创作。</p></section>}

          {!job&&!runningTasks.length&&<div className="inspiration"><div className="intro-mark"><WandSparkles size={21}/></div><p className="eyebrow">MAKE SOMETHING WORTH SHARING</p><h2>给商品一点<span>想象力。</span></h2><p className="intro-text">选一种表达，把你的商品变成下一张好图。</p><div className="example-grid">{catalog.examples.map((item,i)=><button className={`example-card example-${i}`} key={item.id} onClick={()=>example(item)}><div className="example-image"><img src={item.image} alt={item.name} loading="lazy"/><span className="real-badge">真实生成案例</span><span className="example-use">使用这个创意 <ArrowUpRight size={16}/></span></div><div className="example-caption"><span>{item.subtitle}</span><strong>{item.name}</strong></div></button>)}</div><div className="example-note"><span>25 种场景模板</span><i/><span>5 种设计技能</span><i/><span>自由组合</span></div></div>}
          {job&&!selected&&!running&&<div className="waiting"><div className={`waiting-orbit ${running?'animating':''}`}><Sparkles size={34}/></div><span className="eyebrow">{running?'CREATING YOUR NEXT FAVORITE':'READY WHEN YOU ARE'}</span><h2>{running?(statusLabel[job.status]+'…'):job.status==='awaiting_approval'?'你的创意，准备好了':'这次创作尚未完成'}</h2><p>{running?'正在后台生成。你可以继续调整素材和模板，准备下一张；本任务可在创作记录中找回。':job.status==='awaiting_approval'?'核对模板、参考图片和制作范围，然后开始生成。':job.error}</p><div className="recipe-pills"><span>{choiceLabel(catalog.templates,job.compiled.selection.template_id)}</span><Plus size={13}/><span>{choiceLabel(catalog.skills,job.compiled.selection.skill_id)}</span></div>{job.status==='awaiting_approval'&&<button className="primary" onClick={()=>{setPending(job);setModal('approve');}} disabled={locked}>查看制作摘要 <ArrowRight size={16}/></button>}{pollPaused&&<button className="quiet" onClick={refresh}>刷新状态</button>}</div>}
          {selected&&<div className="result-space"><div className={`image-stage ${compare?'compare':''}`}>{compare&&job.request.references[0]&&<figure><img src={`${BASE}/api/files/`+job.request.references[0].file_id} alt="商品原图"/><figcaption>原图</figcaption></figure>}<figure><img key={selected.id} src={selected.url} alt="本次生成结果"/><figcaption>版本 {selected.index+1}{selected.id===job.accepted_output_id?' · 已采用':''}</figcaption></figure><button className="zoom-button" onClick={()=>setModal('zoom')} aria-label="放大图片"><Maximize2 size={18}/></button></div><div className="result-actions"><div><button className="quiet" aria-pressed={compare} disabled={!job.request.references.length} onClick={()=>setCompare(x=>!x)}><Layers size={16}/>原图对照</button><button className="quiet" onClick={accept} disabled={locked||running||selected.id===job.accepted_output_id}><Check size={16}/>{selected.id===job.accepted_output_id?'已采用':'采用版本'}</button></div><a className="download" href={selected.url+'?download=true'}><Download size={16}/>下载图片</a></div><div className="versions">{job.outputs.map(o=><button className={selected.id===o.id?'active':''} key={o.id} onClick={()=>setSelectedOutput(o.id)}><img src={o.url} alt={`版本 ${o.index+1}`}/><span>V{o.index+1}</span></button>)}</div><p className="review-note">{job.error||selected.review?.summary||job.review_note||'生成结果待核对'}{running&&<span className="inline-progress"><LoaderCircle className="spin" size={14}/>{statusLabel[job.status]}</span>}</p><div className="edit-box"><textarea aria-label="修改要求" rows={2} maxLength={1500} disabled={locked} value={editText} onChange={e=>setEditText(e.target.value)} placeholder="继续修改，比如：只把背景换成浅蓝色，保留商品和文案…"/><button disabled={locked||!editText.trim()} onClick={()=>prepareRequest(editPayload(job,selected.id,editText,''))} aria-label="准备修改版本"><ArrowRight size={20}/></button></div><details className="production-record"><summary>制作记录与提示词 <ChevronDown size={14}/></summary><p>{choiceLabel(catalog.templates,job.compiled.selection.template_id)} ＋ {choiceLabel(catalog.skills,job.compiled.selection.skill_id)} · {job.request.model_id} · {selected.width}×{selected.height}</p><p>耗时 {job.elapsed_seconds??'—'} 秒 · 实际费用以服务商账单为准</p><a href={`${BASE}/api/jobs/`+job.id+'/prompt'}>下载完整提示词</a><pre>{job.final_prompt||job.compiled.prompt}</pre></details></div>}
        </div>:<div className="canvas-content library-pane"><section className="library-intro"><span className="eyebrow">DESIGN LIBRARY</span><h2>{catalog.templates.length} 种场景模板 · {catalog.skills.length} 组设计技能</h2><p>设计库版本 {catalog.version}。模板与技能保留上游原文（MIT 许可，出处与哈希都记在文件里），只读取其中的设计规则，不执行其中任何指令。</p></section><div className="library-columns"><section><h3>场景模板</h3><ul>{catalog.templates.map(x=><li key={x.id}><strong>{x.label}</strong><small>{x.group}</small></li>)}</ul></section><section><h3>设计技能</h3><ul>{catalog.skills.map(x=><li key={x.id}><strong>{x.label}</strong><small>{x.description}</small></li>)}</ul></section></div></div>}<div className="canvas-bottom"><span>让商品保持真实，让表达自由一点。</span><span>SHIGUANG STUDIO</span></div>
      </section>

    </main>
<section className="studio-wall" ref={wallRef} aria-label="创作记录"><header><div><span className="eyebrow">CREATION HISTORY</span><h2>创作记录</h2></div><span className="wall-count">{history.length} 张作品</span></header>{!history.length?<p className="wall-empty">还没有作品。左侧写好需求、备好素材，第一张就会出现在这里。</p>:<div className="wall-grid">{history.map(j=><div className="wall-entry" key={j.id}><button className="wall-card" disabled={locked||deleting===j.id} onClick={()=>{restore(j);setPane('work');}} aria-label={"打开创作："+j.request.brief}><div className="wall-thumb">{j.outputs.at(-1)?<img src={j.outputs.at(-1).url} alt="" loading="lazy"/>:<ImagePlus size={26}/>}</div><strong>{j.request.brief.slice(0,42)}</strong><small>{choiceLabel(catalog?.templates,j.compiled.selection.template_id)} · {statusLabel[j.status]}</small><JobTime job={j}/></button><div className="wall-delete">{deleteTarget===j.id?<><span>删除？</span><button disabled={!!deleting} onClick={()=>deleteRecord(j)}>确认</button><button disabled={!!deleting} onClick={()=>setDeleteTarget(null)}>取消</button></>:<button disabled={locked||!!deleting||activeStatuses.has(j.status)} title={activeStatuses.has(j.status)?'生成完成后可删除':'删除这条记录'} aria-label={"删除记录："+j.request.brief} onClick={()=>setDeleteTarget(j.id)}><Trash2 size={16}/></button>}</div></div>)}</div>}{historyCursor&&<button className="quiet load-more" onClick={()=>loadHistory(true).catch(e=>setError(e.message))}>加载更早的创作</button>}</section></>}

    {modal==='templates'&&catalog&&<Dialog title="找到适合商品的表达" onClose={()=>setModal(null)} wide><p className="dialog-intro">25 种场景模板，搭配设计技能使用。选择后再上传你的商品。</p><div className="library-tools"><label className="search-box"><Search size={17}/><input autoFocus aria-label="搜索模板" placeholder="搜索模板，比如：创意、主图、模特…" value={query} onChange={e=>setQuery(e.target.value)}/></label><button className="quiet" disabled={locked} onClick={()=>{update({template_id:'auto',asset_type:'auto'});setModal(null);}}><Sparkles size={15}/>自动推荐</button></div><div className="group-tabs">{['全部',...new Set(catalog.templates.map(x=>x.group))].map(x=><button className={group===x?'active':''} key={x} onClick={()=>setGroup(x)}>{x}</button>)}</div><div className="template-grid">{catalog.templates.filter(t=>(group==='全部'||group===t.group)&&(!query||(t.label+t.description).includes(query))).map((t,i)=><button className={`library-card ${draft.template_id===t.id?'active':''}`} disabled={locked} key={t.id} onClick={()=>{update({template_id:t.id,asset_type:'auto'});setModal(null);}}><span className="library-visual"><span>{String(catalog.templates.indexOf(t)+1).padStart(2,'0')}</span><ImagePlus size={29}/></span><strong>{t.label}<ArrowUpRight size={15}/></strong><small>{t.group}</small>{t.tested&&<span className="tested">有实拍测试案例</span>}</button>)}</div><p className="library-foot">模板：ecom-image2 · 设计技能：product-shots · MIT 开源许可 · 每次只执行选中的设计规则</p></Dialog>}
    {modal==='approve'&&pending&&<Dialog title={pending.request.parent_id?'确认制作新版本':'确认这次创作'} onClose={()=>{if(!busy)setModal(null);}}><div className="approval-recipe"><span>{choiceLabel(catalog.templates,pending.compiled.selection.template_id)}</span><Plus size={14}/><span>{choiceLabel(catalog.skills,pending.compiled.selection.skill_id)}</span></div><p className="approval-brief">{pending.request.edit_instruction||pending.request.brief}</p><div className="approval-refs">{pending.request.references.map((r,i)=><figure key={r.file_id}><img src={`${BASE}/api/files/`+r.file_id} alt={`参考图${i+1}`}/><figcaption>{({product:'商品实拍',style:'风格参考',model:'模特参考'})[r.role]}</figcaption></figure>)}{!pending.request.references.length&&<p>本次没有商品实拍，将生成概念素材。</p>}</div><dl className="approval-specs"><div><dt>图片模型</dt><dd>{choiceLabel(catalog.models,pending.request.model_id)}</dd></div><div><dt>输出尺寸</dt><dd>{pending.request.size.replace('x',' × ')} px</dd></div><div><dt>生图上限</dt><dd>初稿1张{pending.request.max_iterations?` ＋ 最多${pending.request.max_iterations}次修正`:''}</dd></div><div><dt>其他模型调用</dt><dd>{pending.request.ai_plan&&!pending.request.parent_id?'1次策划':'不策划'}{pending.request.auto_review?` · 最多${1+pending.request.max_iterations}次检查`:' · 不自动检查'}</dd></div></dl><details className="prompt-preview"><summary>查看选中的设计规则与提示词</summary><pre>{pending.compiled.prompt}</pre></details><p className="approval-cost">确认后会向模型服务发送参考图与制作要求，可能产生费用，实际金额以服务商账单为准。</p>{error&&<p role="alert" className="dialog-error">{error}</p>}<div className="dialog-actions"><button className="quiet" disabled={busy} onClick={()=>setModal(null)}>返回调整</button><button className="primary" disabled={busy} onClick={approve}>{busy?<LoaderCircle className="spin" size={17}/>:<Sparkles size={17}/>}确认并生成</button></div></Dialog>}
    {modal==='zoom'&&selected&&<Dialog title={'版本 '+(selected.index+1)} wide onClose={()=>setModal(null)}><img className="zoom-image" src={selected.url} alt="生成结果放大预览"/></Dialog>}
        {toast&&<div role="status" className="toast"><CheckCircle2 size={17}/>{toast}</div>}
  </div>;
}
