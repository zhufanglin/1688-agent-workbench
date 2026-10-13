import React, {useEffect, useRef, useState} from 'react';
import {ArrowLeft, ArrowRight, Check, Download, ImagePlus, LoaderCircle, Search, Sparkles, Upload} from 'lucide-react';
import {templateApi} from '../services/templateApi';
import {apiClient} from '../services/apiClient';
import {categoryLabels, shouldPoll, canConfirm, filterTemplates, jobStatusLabel} from '../data/templateLibrary';
import './template-library.css';
import {TextQualityStatus} from '../components/agent/TextQualityStatus';
import {newId} from '../utils/uid';

export default function TemplateLibrary() {
  const [catalog,setCatalog]=useState(null), [category,setCategory]=useState('all'), [query,setQuery]=useState('');
  const [selected,setSelected]=useState(null), [name,setName]=useState(''), [points,setPoints]=useState('');
  const [styleFile,setStyleFile]=useState(null),[modelFile,setModelFile]=useState(null),[brief,setBrief]=useState('');
  const [file,setFile]=useState(null), [source,setSource]=useState(''), [job,setJob]=useState(null);
  const [history,setHistory]=useState([]), [busy,setBusy]=useState(false), [error,setError]=useState('');
  const [pollPaused,setPollPaused]=useState(false);
  const requestId=useRef(null), selectionVersion=useRef(0), formRef=useRef(null), fileInput=useRef(null);

  useEffect(()=>{
    let active=true;
    const initialVersion=selectionVersion.current;
    Promise.all([templateApi.catalog(),templateApi.jobs()]).then(([data,jobs])=>{
      if (!active) return;
      setCatalog(data);setHistory(jobs);
      const saved=new URLSearchParams(window.location.hash.split('?')[1]||'').get('job');
      if (saved) templateApi.job(saved).then(value=>{if(active&&selectionVersion.current===initialVersion)setJob(value);}).catch(e=>{if(active&&selectionVersion.current===initialVersion)setError(e.message);});
    }).catch(e=>{if(active)setError(e.message);});
    return ()=>{active=false;};
  },[]);

  useEffect(()=>()=>{selectionVersion.current+=1;},[]);
  useEffect(()=>{if(!file)return; const url=URL.createObjectURL(file);setSource(url);return()=>URL.revokeObjectURL(url);},[file]);
  useEffect(()=>{
    if (!shouldPoll(job) || pollPaused) return;
    let active=true, timer;
    const refresh=async()=>{
      try {
        const value=await templateApi.job(job.id);
        if(!active)return;
        setJob(value);
        if(shouldPoll(value))timer=setTimeout(refresh,2000);
        else templateApi.jobs().then(items=>{if(active)setHistory(items);}).catch(()=>{});
      } catch(e){if(active){setError(`状态读取失败：${e.message}。可刷新状态，不会重新生成。`);setPollPaused(true);}}
    };
    timer=setTimeout(refresh,1200);
    return()=>{active=false;clearTimeout(timer);};
  },[job?.id,job?.status,job?.dispatch_started,pollPaused]);

  function openTemplate(item) {
    selectionVersion.current+=1;setStyleFile(null);setModelFile(null);setBrief('');setSelected(item);setJob(null);setError('');setPollPaused(false);requestId.current=null;
    window.history.replaceState(null,'','#/templates');
    setTimeout(()=>formRef.current?.scrollIntoView({behavior:'smooth',block:'start'}),0);
  }
  function resetDraft(){requestId.current=null;}
  async function prepare(event){
    event.preventDefault();if(busy||!file||!name.trim())return;
    const version=selectionVersion.current;
    setBusy(true);setError('');
    try {
      // Retain an uploaded id and request key across uncertain prepare responses.
      if(!requestId.current)requestId.current={key:newId(),fileId:null};
      if(!requestId.current.fileId){const saved=await templateApi.upload(file);requestId.current.fileId=saved.id;}
      if(styleFile&&!requestId.current.styleId)requestId.current.styleId=(await templateApi.upload(styleFile)).id;
      if(modelFile&&!requestId.current.modelId)requestId.current.modelId=(await templateApi.upload(modelFile)).id;
      const result=await templateApi.prepare({style_file_id:requestId.current.styleId||null,model_file_id:requestId.current.modelId||null,creative_brief:brief,template_id:selected.id,product_name:name.trim(),selling_points:points.trim(),reference_file_id:requestId.current.fileId,request_id:requestId.current.key});
      if(version!==selectionVersion.current)return;
      setJob(result);window.history.replaceState(null,'',`#/templates?job=${result.id}`);
      setHistory(await templateApi.jobs());
    }catch(e){if(version===selectionVersion.current)setError(e.message);}
    finally{setBusy(false);}
  }
  async function generate(){
    if(busy||!job)return;setBusy(true);setError('');setPollPaused(false);
    try {
      if(canConfirm(job))await apiClient.approveConfirmation(job.confirmation.id,{version:job.confirmation.version,idempotency_key:`template-approve:${job.id}`});
      const result=await templateApi.run(job.id);setJob(result);
    }catch(e){setError(e.message);try{setJob(await templateApi.job(job.id));}catch{}}
    finally{setBusy(false);}
  }
  async function refresh(){setError('');try{setJob(await templateApi.job(job.id));setPollPaused(false);}catch(e){setError(e.message);}}
  async function restore(item){if(busy)return;const version=++selectionVersion.current;setBusy(true);setError('');try{const value=await templateApi.job(item.id);if(version!==selectionVersion.current)return;setJob(value);setSelected(null);setPollPaused(false);window.history.replaceState(null,'',`#/templates?job=${item.id}`);}catch(e){if(version===selectionVersion.current)setError(e.message);}finally{setBusy(false);}}
  const items=filterTemplates(catalog?.templates||[],category,query);
  return <div className="template-library">
    <header className="tl-hero"><div><p className="tl-eyebrow">PRODUCT VISUAL STUDIO</p><h1>为你的商品，选一个好画面。</h1><p>选择风格，上传真实商品图，先生成一张预览。</p><div className="tl-steps"><span>01 选择模板</span><span>02 上传商品</span><span>03 生成与检查</span></div></div><div className="tl-hero-mark" aria-hidden="true"><Sparkles size={45}/><span>从商品到画面</span></div></header>
    {error&&<div role="alert" className="tl-error">{error}{!catalog&&<button onClick={()=>window.location.reload()}>重新加载</button>}</div>}
    {!catalog&&!error&&<p role="status"><LoaderCircle size={18} className="spin"/>正在加载模板…</p>}
    {catalog&&<>
      <div className="tl-toolbar"><div className="tl-categories" aria-label="按用途筛选">{Object.entries(categoryLabels).map(([key,label])=><button key={key} aria-pressed={category===key} onClick={()=>setCategory(key)}>{label}</button>)}</div><label className="tl-search"><Search size={17}/><input aria-label="搜索模板" placeholder="搜索场景、风格…" value={query} onChange={e=>setQuery(e.target.value)}/></label></div>
      <div className="tl-notice"><span className="tl-dot"/>当前 {catalog?.templates?.length || 0} 个模板入口待实图验证。卡片展示制作方向，暂无已验证效果样图。</div>
      <div className="tl-grid">{items.map((item,index)=><button className={`tl-card ${selected?.id===item.id?'selected':''}`} key={item.id} onClick={()=>openTemplate(item)} disabled={busy||shouldPoll(job)} aria-label={`选择${item.name}`}>
        <div className={`tl-card-art tl-art-${item.id}`}>{item.example?.url?<img src={item.example.url} alt={`${item.name}已验证效果`}/>:<><span className="tl-index">0{index+1} / {categoryLabels[item.category]}</span><ImagePlus size={42}/><span className="tl-no-example">效果样图待验证</span></>}<span className="tl-badge">待验证</span></div>
        <div className="tl-card-body"><h2>{item.name}<ArrowRight size={18}/></h2><p>{item.description}</p><footer><span>1 张 · {item.size}</span><span>使用模板</span></footer></div>
      </button>)}</div>
      {!items.length&&<p className="tl-empty">没有找到匹配模板，请调整分类或搜索词。</p>}
    </>}
    {selected&&!job&&<section className="tl-compose" ref={formRef} aria-label="准备商品图片"><header><div><small>已选模板</small><h2>{selected.name}</h2></div><button className="tl-quiet" disabled={busy} onClick={()=>setSelected(null)}><ArrowLeft size={16}/>返回模板</button></header><form onSubmit={prepare}><fieldset disabled={busy}><div className="tl-upload"><input ref={fileInput} id="tl-file" aria-label="商品原图" type="file" accept="image/png,image/jpeg,image/webp" onChange={e=>{setFile(e.target.files?.[0]||null);resetDraft();}}/>{file&&source?<img src={source} alt="所选商品原图"/>:<Upload size={32}/>}<label htmlFor="tl-file">{file?file.name:'选择真实商品图'}</label><p>PNG / JPG / WebP · 最多 50 MB<br/>清晰展示商品结构、颜色和标签</p></div><div className="tl-fields"><p>{selected.execution_scope || "单张预览"}</p><label>风格／构图参考图{selected.required_roles?.includes("style")?"（必填）":"（可选）"}<input aria-label="风格参考图" type="file" accept="image/png,image/jpeg,image/webp" required={selected.required_roles?.includes("style")} onChange={e=>{setStyleFile(e.target.files?.[0]||null);resetDraft();}}/></label>{selected.optional_roles?.includes("model")&&<label>模特参考图（可选，仅参考人物）<input aria-label="模特参考图" type="file" accept="image/png,image/jpeg,image/webp" onChange={e=>{setModelFile(e.target.files?.[0]||null);resetDraft();}}/></label>}<label>商品名称<input value={name} onChange={e=>{setName(e.target.value);resetDraft();}} maxLength={100} required placeholder="例如：不锈钢随行杯"/></label><label>真实卖点<textarea value={points} onChange={e=>{setPoints(e.target.value);resetDraft();}} maxLength={800} required={selected.input_requirements.length>2} placeholder="填写已确认的材质、结构或使用特点。不要填写未经核实的功效。" rows={4}/></label><label>创意要求<textarea value={brief} maxLength={4000} rows={2} placeholder="例如背景、姿势、构图或想保留的细节" onChange={e=>{setBrief(e.target.value);resetDraft();}}/></label><p className="tl-help">{selected.workflow==="xinghe-detail-native"?"模型一次生成完整长图与文案，本地检查不改动图片。":"按所选模板生成单张画面，保留商品事实。"}</p><button className="tl-primary" type="submit" disabled={!file||!name.trim()||busy||!catalog?.generation_available}>{busy?<LoaderCircle size={17} className="spin"/>:<ArrowRight size={17}/>}准备单张预览</button><small>{catalog?.generation_available?'准备步骤不调用模型；下一步确认后才开始生成。':'生图服务尚未配置，请联系管理员。'}</small></div></fieldset></form></section>}
    {job&&<section className="tl-job" aria-label="图片生成任务"><header><div><small>单张预览</small><h2>{job.title}</h2></div><span className="tl-job-status" role="status">{shouldPoll(job)&&<LoaderCircle size={16} className="spin"/>}{jobStatusLabel(job)}</span></header>
      {job.error&&<p className="tl-error" role="alert">{job.error.message}</p>}
      {canConfirm(job)&&<div className="tl-confirm"><h3>确认生成 1 张图片</h3><p>{job.template_name} · {job.size} · {job.provenance?.name}</p><p>{job.execution_scope}</p><div>{job.reference_roles?.map(ref=><span key={ref.role} style={{display:"inline-block",marginRight:12}}><img width="70" height="70" style={{objectFit:"contain"}} src={`/api/files/${ref.file_id}/content?inline=true`} alt={({product:"商品原图",model:"模特参考",style:"风格参考"})[ref.role]}/><small>{({product:"商品原图",model:"模特参考",style:"风格参考"})[ref.role]}</small></span>)}</div><p>本次最多调用 1 次生图{job.visual_analysis_calls?"、2 次视觉分析":""}，可能产生费用。实际金额以服务商账单为准，结果不会自动采用。</p><button className="tl-primary" onClick={generate} disabled={busy}>{busy?<LoaderCircle className="spin" size={17}/>:<Sparkles size={17}/>}确认并生成 1 张</button></div>}
      {job.status==='queued'&&!job.dispatch_started&&job.confirmation?.status==='approved'&&<button className="tl-primary" onClick={generate} disabled={busy}>开始已确认的生成</button>}
      {pollPaused&&<button className="tl-quiet" onClick={refresh}>刷新状态（不会重新生成）</button>}
      <div className="tl-results"><figure><img src={job.reference_preview_url} alt="本次任务的商品原图"/><figcaption>商品参考图</figcaption></figure>{job.images?.length?job.images.map(image=><figure key={image.image_call_id}>{image.preview_url?<img src={image.preview_url} alt="本次生成预览"/>:<div className="tl-result-empty">生成文件已不可用</div>}<TextQualityStatus quality={image.text_quality}/><figcaption>生成预览 · 待人工检查{image.file_url&&<a href={image.file_url} download><Download size={15}/>下载图片</a>}</figcaption></figure>):<div className="tl-result-empty"><ImagePlus size={34}/><p>{shouldPoll(job)?'正在生成，完成后会显示在这里':'生成结果将在这里展示'}</p><small>结果来自本次真实请求</small></div>}</div>
      <p className="tl-help">{job.review_note}</p><div className="tl-job-footer"><span>{job.latency_ms!=null?`生成耗时 ${(job.latency_ms/1000).toFixed(1)} 秒`:'耗时待生成完成后记录'}</span><a href={`#/tasks?id=${job.id}`}>任务详情</a><a href="#/usage">查看用量</a><button className="tl-quiet" disabled={busy||shouldPoll(job)} onClick={()=>{setJob(null);setSelected(null);requestId.current=null;window.history.replaceState(null,'','#/templates');}}>选择其他模板</button></div>
      <details><summary>制作来源与任务记录</summary><p>{job.workflow} · {job.provenance.name} · {job.provenance.adapter_version}</p><p>来源版本：{job.provenance.version}</p><p>{job.cost_note}</p><code>{job.id}</code></details>
    </section>}
    {history.length>0&&<section className="tl-history"><h2>最近的模板任务</h2>{history.slice(0,8).map(item=><button key={item.id} disabled={busy||shouldPoll(job)} onClick={()=>restore(item)}><span>{item.title}</span><span>{jobStatusLabel(item)} <ArrowRight size={14}/></span></button>)}</section>}
    <footer className="tl-page-footer"><Check size={15}/>保持商品真实 · 一次先试一张 · 生成后人工检查</footer>
  </div>;
}
