import React,{useEffect,useRef,useState} from 'react';
import {templateApi} from '../../services/templateApi';
import {apiClient} from '../../services/apiClient';
import {TextQualityStatus} from './TextQualityStatus';
import {nativeJobActions,skillDisplayName,nativeJobImage} from '../../data/chatSkillFlow';
import {shouldPoll,jobStatusLabel} from '../../data/templateLibrary';
import './detail-page-card.css';

export function NativeDetailCard({jobId,text}) {
  const [job,setJob]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[revision,setRevision]=useState(0),[uncertain,setUncertain]=useState(false);
  const mutationLock=useRef(false);
  useEffect(()=>{
    let active=true,timer;
    const load=async()=>{try{const data=await templateApi.job(jobId);if(!active)return;setJob(data);
      if(data.dispatch_started||['completed','failed','needs_attention','interrupted'].includes(data.status)||data.confirmation?.status!=='pending')setUncertain(false);
      if(shouldPoll(data))timer=setTimeout(load,2500);
    }catch(e){if(active)setError(e.message);}};
    load();return()=>{active=false;clearTimeout(timer);};
  },[jobId,revision]);
  async function generate(){
    const allowed=nativeJobActions(job,uncertain);if(mutationLock.current||(!allowed.approve&&!allowed.dispatch))return;mutationLock.current=true;setBusy(true);setError('');
    try{
      if(job.confirmation?.status==='pending')await apiClient.approveConfirmation(job.confirmation.id,{version:job.confirmation.version,idempotency_key:`native:${jobId}`});
      setJob(await templateApi.run(jobId));setRevision(value=>value+1);
    }catch(e){setError(e.message);setUncertain(true);}finally{mutationLock.current=false;setBusy(false);}
  }
  async function reject(){
    if(mutationLock.current||!nativeJobActions(job,uncertain).approve)return;
    mutationLock.current=true;setBusy(true);setError('');
    try{await apiClient.rejectConfirmation(job.confirmation.id,{version:job.confirmation.version,idempotency_key:`native-reject:${jobId}`});setRevision(v=>v+1)}catch(e){setError(e.message);setUncertain(true)}finally{mutationLock.current=false;setBusy(false)}
  }
  const actions=nativeJobActions(job,uncertain);
  const result=nativeJobImage(job);
  return <section className="agent-detail-page-card"><header><strong>{job?.template_name || "商品图预览"}</strong><span>1 张 · {job?.size}</span></header><p>{text}</p>{job&&<><p>使用 Skill：{skillDisplayName(job.provenance?.name)} · 设计规则适配</p><p>{job.execution_scope} · {jobStatusLabel(job)}</p></>}{job?.reference_roles&&<div>{job.reference_roles.map(ref=><span key={ref.role} style={{display:"inline-block",marginRight:12}}><img width="70" height="70" style={{objectFit:"contain"}} src={`/api/files/${ref.file_id}/content?inline=true`} alt={({product:"商品原图",model:"模特参考",style:"风格参考"})[ref.role]}/><small>{({product:"商品原图",model:"模特参考",style:"风格参考"})[ref.role]}</small></span>)}</div>}
    {error&&<p role="alert">{error}</p>}
    {!job&&<p>正在读取任务…</p>}
    {(actions.approve||actions.dispatch)&&<><p>本次最多调用 1 次生图{job.visual_analysis_calls?'、2 次视觉分析（商品与版式规划、生成后审核）':''}，可能产生费用；{job.rendering_mode==="native-complete"?"模型统一生成画面和文案，本地仅检查文字，不覆盖排字。":"按所选设计规则生成商品图，需人工核对商品保真。"}不自动付费重试。</p><button disabled={busy} onClick={generate}>{actions.approve?'确认并生成':'继续已批准的生成'}</button>{actions.approve&&<button disabled={busy} onClick={reject}>取消这次生成</button>}</>}
    {uncertain&&<p role="alert">提交结果未确认，已暂停操作。请刷新核对状态，不会自动重复提交。</p>}
    {job?.dispatch_started&&!result&&<p role="status">{['failed','needs_attention','interrupted'].includes(job.status)?'任务已停止，不会自动重复收费调用。':'正在生成或检查文字…'}</p>}
    {result&&<><TextQualityStatus quality={result.text_quality}/><a href={result.text_quality?.corrected_url || result.file_url} target="_blank" rel="noreferrer"><img style={{width:'100%',height:'auto'}} src={`${result.text_quality?.corrected_url || result.file_url}?inline=true`} alt="生成商品图，需核对外观和商品标签"/></a><a href={result.file_url} download>下载原图</a></>}
    <footer><button disabled={busy} onClick={()=>{setError('');setRevision(value=>value+1);}}>刷新状态</button></footer>
  </section>;
}
