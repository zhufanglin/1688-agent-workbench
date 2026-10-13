import React,{useEffect,useRef,useState} from 'react';
import { listingApi } from '../services/listingApi.js';

export default function ListingSingleTest(){
 const [data,setData]=useState(null),[title,setTitle]=useState(''),[result,setResult]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const pending=useRef(null),lock=useRef(false);
 useEffect(()=>{let alive=true;listingApi.singleItemTest().then(value=>{if(alive){setData(value);setTitle(value.product.title);setResult(value.latest);}}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[]);
 async function run(){
  if(lock.current||!data)return;
  lock.current=true;setBusy(true);setError('');
  pending.current??={request_id:crypto.randomUUID(),mode:'simulation',title,draft_id:data.draft_id};
  try{setResult(await listingApi.singleItemTest(pending.current));pending.current=null;}
  catch(e){setError(e.message+'；可重试同一次本地请求。');}
  finally{lock.current=false;setBusy(false);}
 }
 return <section className="panel" style={{padding:24,marginBottom:24}} aria-label="单商品自动上架测试">
  <h2>单商品自动上架测试</h2>
  <p>当前阶段：本地模拟 · 真实浏览器未连接</p>
  <p>验证标题资料传递、存储和读回。测试不会访问1688，也不会保存或发布平台商品。</p>
  {error&&<p role="alert">{error}</p>}
  {data&&<><p>商品：{data.product.product_id} · 原图校验{data.material_verified?'通过':'失败'}</p>
   <p>草稿编号：{data.draft_id}（来自之前手动保存，未由程序核实）</p>
   <label style={{display:'grid',gap:8}}>测试标题<input aria-label="单商品测试标题" value={title} maxLength={60} disabled={busy||Boolean(pending.current)} onChange={e=>setTitle(e.target.value)} /></label>
   <p>示例价格 ¥{data.product.skus[0].price} · 库存 {data.product.skus[0].stock} · 起订量 {data.product.minimum_order}；本次仅测试标题。</p>
   <button className="primary-button" disabled={busy||!title.trim()||!data.material_verified} onClick={run}>{busy?'正在运行本地测试':pending.current?'重试本地请求':'运行本地模拟测试'}</button>
   <p style={{marginTop:12,color:'#5f5e5a'}}>本地模拟只验证资料传递，不访问 1688。真实填写与保存草稿请用下方「人工确认后写店铺草稿」里的受控浏览器执行器（带人工确认单，永不发布）。</p>
  </>}
  {!data&&!error&&<p>正在读取测试商品…</p>}
  {result&&<div role="status"><h3>{result.status==='SIMULATION_PASSED'?'本地模拟通过':'本地模拟失败'}</h3><p>{result.message}</p><ol>{result.steps.map(step=><li key={step.label}>{step.label}：{step.status==='passed'?'通过':step.status==='blocked'?'未执行':'失败'}</li>)}</ol><p>读回标题：{result.readback_title}</p><small>记录编号：{result.id}</small></div>}
 </section>;
}
