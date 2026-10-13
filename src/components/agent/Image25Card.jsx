import React,{useEffect,useRef,useState} from 'react';
import {ecommerceApi} from '../../services/ecommerceApi';
import './image-result-card.css';

const active=new Set(['queued','planning','generating','reviewing','correcting']);
const terminal=new Set(['completed','needs_review','failed_or_uncertain','interrupted']);
const statusNames={waiting_confirmation:'等待确认',queued:'排队中',planning:'正在整理画面要求',generating:'正在生图',reviewing:'正在检查图片',correcting:'正在修正',completed:'生成完成',needs_review:'图片需要检查',failed_or_uncertain:'执行失败或结果待核实',interrupted:'执行已中断',rejected:'已取消',expired:'确认已过期'};
function ImageProgress({job,error}){
 if(!active.has(job.status)||error)return null;
 const stage={queued:0,planning:0,generating:1,reviewing:2,correcting:1}[job.status];
 const round=job.attempts?.length||0;
 const detail=job.status==='correcting'&&round>0&&job.request?.max_iterations
  ?`正在进行第 ${round}/${job.request.max_iterations} 轮修正`:statusNames[job.status];
 return <div className="image-generation-progress">
  <div className="image-generation-track" role="progressbar" aria-label="图片生成进度" aria-valuetext={detail}>
   {[0,1,2,3].map(index=><span key={index} className={index<stage?'is-done':index===stage?'is-current':''}/>)}
  </div>
  <ol className="image-generation-steps" aria-label="生成阶段">
   {['整理需求','生成图片','检查效果','完成'].map((label,index)=><li key={label} aria-current={index===stage?'step':undefined}>{label}</li>)}
  </ol>
  <p className="image-generation-detail" role="status">{job.status==='queued'?'任务已排队，等待开始':detail} · 自动更新</p>
 </div>;
}
export function Image25Card({jobId,text}){
 const [job,setJob]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[uncertain,setUncertain]=useState(false),[revision,setRevision]=useState(0);
 const lock=useRef(false);
 useEffect(()=>{
  let alive=true,timer;
  setJob(null);setError('');
  const load=async()=>{try{const value=await ecommerceApi.get(jobId);if(!alive)return;setJob(value);
   if(value.status!=='waiting_confirmation')setUncertain(false);
   if(active.has(value.status))timer=setTimeout(load,2500);
  }catch(e){if(alive)setError(e.message);}};
  void load();return()=>{alive=false;clearTimeout(timer);};
 },[jobId,revision]);
 async function decide(approve){
  if(lock.current||!job||uncertain||job.status!=='waiting_confirmation')return;
  lock.current=true;setBusy(true);setError('');
  try{const value=await ecommerceApi.decide(jobId,job.approval.version,approve);setJob(value);setRevision(v=>v+1);}
  catch(e){setUncertain(true);setError(e.message+'；请刷新核对，不要重复提交。');}
  finally{lock.current=false;setBusy(false);}
 }
 async function review(fileId){
  if(lock.current||!job||!terminal.has(job.status))return;
  if(!window.confirm('确认采用这张图片？请先核对商品外观与文字。'))return;
  lock.current=true;setBusy(true);setError('');
  try{setJob(await ecommerceApi.review(jobId,fileId,job.review_revision,'accepted'));}
  catch(e){setError(e.message+'；请刷新核对采用状态。');}
  finally{lock.current=false;setBusy(false);}
 }
 return <Image25View review={review} job={job} text={text} error={error} busy={busy} uncertain={uncertain} decide={decide} refresh={()=>setRevision(v=>v+1)}/>;
}
export function Image25View({job,text,error='',busy=false,uncertain=false,decide=()=>{},refresh=()=>{},review=()=>{}}){
 return <section className="image25-card image-result-card" aria-label="图片生成结果">
  {error&&<p role="alert">暂时无法更新结果，请刷新核对。请勿重复提交生成请求。</p>}
  {job?<><strong>{statusNames[job.status]||'状态待核对'}</strong>
   <ImageProgress job={job} error={error}/>
   {terminal.has(job.status)&&job.outcome_message&&<p className="image-result-hint">{job.outcome_message}</p>}
   {job.status==='waiting_confirmation'&&<><p>确认后开始生成图片{job.request?.size ? `（${job.request.size}）` : ''}，可能包含自动检查和修正，会产生费用。</p><button className="primary-button" disabled={busy||uncertain} onClick={()=>decide(true)}>确认生成（会产生费用）</button> <button className="secondary-button" disabled={busy||uncertain} onClick={()=>decide(false)}>取消</button></>}
   {job.request?.generation_mode==='text'&&<p>概念素材：未使用真实商品原图。</p>}
   {job.attempts?.length>0&&<p className="image-result-hint">共 {job.attempts.length} 个版本 · 点击图片放大，下载请前往「图像」或素材库。</p>}
   {(job.attempts||[]).map((candidate,index)=><figure key={candidate.file_id}>
    <h4>版本 {index + 1}{job.result?.file_id===candidate.file_id?(candidate.quality?.passed?' · 推荐版本':' · 保留候选'):''}{job.accepted_file_id===candidate.file_id?' · 已采用':''}</h4>
    <a href={candidate.preview_url} target="_blank" rel="noopener noreferrer"><img src={candidate.preview_url} alt={`商品图片 · 版本 ${index + 1}`} loading="lazy"/></a>
    <figcaption>{candidate.quality?.passed ? '使用前请核对商品外观与文字。' : candidate.quality ? '图片中可能存在文字或外观差异，请检查后再使用。' : '图片已保存，正在等待检查。'}</figcaption>
   </figure>)}
  </>:<p role="status">正在读取生图任务…</p>}
  {(!job||error||uncertain||active.has(job.status))&&<button className="secondary-button" disabled={busy} onClick={refresh}>刷新结果</button>}
 </section>;
}
