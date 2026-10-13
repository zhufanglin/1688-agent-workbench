import React,{useEffect,useState} from 'react';
import {X} from 'lucide-react';
import {AssistantAvatar} from './AssistantAvatar';
import './global-assistant.css';

const pages={'/dashboard':'任务中心','/listing':'商品与上架','/files':'素材库','/collector':'同行采集','/tasks':'执行详情','/confirmations':'人工确认','/usage':'用量设置','/agent':'Agent对话'};

/**
 * 阶段3（2026-10-08）：全局助手改为「带上下文跳转」。
 * 原来这里内嵌了第二份完整 AgentWorkbench——同一会话两个实例、状态不同步、请求双份。
 * 现在全系统只有 Agent 页那一个工作台实例；悬浮助手只负责捕获页面选中内容
 * （如上架任务摘要，来自 workbench:assistant-context 事件）并一键跳转过去。
 */
export default function GlobalAssistant({route}){
 const [open,setOpen]=useState(false);
 const [selection,setSelection]=useState(null);
 useEffect(()=>{const receive=e=>setSelection(e.detail);window.addEventListener('workbench:assistant-context',receive);return()=>window.removeEventListener('workbench:assistant-context',receive);},[]);
 useEffect(()=>{const close=e=>{if(e.key==='Escape')setOpen(false);};window.addEventListener('keydown',close);return()=>window.removeEventListener('keydown',close);},[]);
 const selected=selection?.route===route?selection.data:null;
 const goAgent=()=>{setOpen(false);window.location.hash='/agent';};
 return <div className="global-assistant">
  <section className="global-assistant-panel global-assistant-panel-compact" hidden={!open} aria-label="项目助手">
   <header><div><strong>项目助手</strong><small>当前：{pages[route]||'工作台'}</small></div><button onClick={()=>setOpen(false)} aria-label="收起项目助手"><X size={20}/></button></header>
   <div className="global-assistant-card-body">
    {selected? (<>
      <p>已捕获当前页面的选中内容：</p>
      <pre>{selected.title||JSON.stringify(selected).slice(0,300)}</pre>
      <p className="global-assistant-note">{selected.note||'带着它去 Agent，直接说要做什么。'}</p>
    </>) : (
      <p>要整理资料、生成素材或发起任务，去 Agent 说一句话就行；需要人工确认时会自动暂停。</p>
    )}
    <button type="button" className="primary-button" onClick={goAgent}>在 Agent 中打开</button>
   </div>
  </section>
  <AssistantAvatar open={open} onToggle={()=>setOpen(!open)}/>
 </div>;
}
