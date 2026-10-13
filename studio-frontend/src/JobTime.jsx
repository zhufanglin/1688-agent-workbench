import React,{useEffect,useState} from 'react';
import {Clock3} from 'lucide-react';
import {activeStatuses} from './state';

export function durationLabel(seconds){
  if(typeof seconds!=='number'||!Number.isFinite(seconds)||seconds<0)return '暂无记录';
  const total=Math.floor(seconds),minutes=Math.floor(total/60);
  return minutes?`${minutes}分${String(total%60).padStart(2,'0')}秒`:`${total}秒`;
}
export default function JobTime({job}){
  const [now,setNow]=useState(Date.now);
  const running=activeStatuses.has(job?.status);
  useEffect(()=>{setNow(Date.now());if(!running)return;const timer=setInterval(()=>setNow(Date.now()),1000);return()=>clearInterval(timer);},[job?.id,running]);
  if(!job||job.status==='awaiting_approval')return null;
  const started=Date.parse(job.approved_at);
  const seconds=running?(Number.isFinite(started)?Math.max(0,(now-started)/1000):null):job.elapsed_seconds;
  return <span className="job-time" title={running?'从确认生成开始计时，包含排队等待':'本次任务总耗时，包含策划、生图和检查（如开启）'}><Clock3 size={14}/>{running?'已等待':'总耗时'} {durationLabel(seconds)}</span>;
}
