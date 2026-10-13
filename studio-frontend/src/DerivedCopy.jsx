import React,{useEffect,useRef,useState} from 'react';
import {post} from './api';
import {Type} from 'lucide-react';

// 「画面文案」原来是一个可填的面板（模式 + 文案内容 + 让 Agent 帮我拟）。
// 2026-09-16 用户判断它冗余：「此功能应该在用户写提示词时就能完成的」。
// 现在**没有填写入口**了 —— 文案由后端 `copy.derive_copy(brief)` 从需求推导，
// 这里只把推导结果**回显**出来。
//
// 为什么还要回显：自动识别最怕变成黑箱。用户写「下面写“限时特惠”」，
// 得看得见"它认出了这句会被逐字印在图上"，否则出了问题无从察觉。
// 这个接口是纯计算，不调用模型、不花钱。
export default function DerivedCopy({brief}){
  const [state,setState]=useState({copy_mode:'none',copy_text:'',note:''});
  const timer=useRef(null),alive=useRef(true);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;clearTimeout(timer.current);};},[]);
  useEffect(()=>{
    clearTimeout(timer.current);
    const value=(brief||'').trim();
    if(!value){setState({copy_mode:'none',copy_text:'',note:'需求里没写要加到画面上的文字，本次不添加叠加文案（商品自己已有的印字与标志会保留）。'});return;}
    timer.current=setTimeout(()=>{
      post('/copy/derive',{brief:value})
        .then(data=>{if(alive.current)setState(data);})
        .catch(()=>{if(alive.current)setState({copy_mode:'none',copy_text:'',note:'（暂时读不到画面文字的处理方式）'});});
    },400);
    return ()=>clearTimeout(timer.current);
  },[brief]);
  const exact=state.copy_mode==='exact';
  return <p className={'copy-echo'+(exact?' exact':'')} aria-live="polite">
    <Type size={14}/><span>{state.note}</span>
    {exact&&state.evidence?.length?<small>依据：{state.evidence.map(x=>`「${x}」`).join('／')}</small>:null}
  </p>;
}
