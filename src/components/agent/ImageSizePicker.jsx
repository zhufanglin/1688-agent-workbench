import React, {useCallback,useEffect,useState} from 'react';
import {createPortal} from 'react-dom';
import {Image as ImageIcon} from 'lucide-react';
import {Modal} from '../UI';
import {AnimatedSelect} from './AnimatedSelect';
import './image-size-picker.css';

const defaults={main_images:'2048x2048',detail_images:'1728x2304',sku_images:'2048x2048',slots:{}};
const groups=[['main_images','主图'],['detail_images','详情图'],['sku_images','SKU 图']];
const options=[['2048x2048','1:1 方图'],['1728x2304','3:4 竖图'],['2304x1728','4:3 横图'],['2560x1440','16:9 横图'],['1440x2560','9:16 竖图'],['2496x1664','3:2 横图'],['1664x2496','2:3 竖图']].map(([value,label])=>({value,label:`${label} · ${value}`}));

export function validateSizeChoices(value) {
 for(const [key,size] of [...groups.map(([key])=>[key,value[key]]),...Object.entries(value.slots||{})]){
  if(!size) return '请填写全部分组的宽高像素。';
  if(!/^[1-9][0-9]{1,4}x[1-9][0-9]{1,4}$/.test(size)) return '尺寸须填写整数宽高像素。';
  const [w,h]=size.split('x').map(Number);
  if(w*h<3686400||w*h>16777216||w/h<1/16||w/h>16) return '像素总数须为 3,686,400–16,777,216，宽高比须在 1:16–16:1。';
  if(!groups.some(([group])=>group===key)&&!/^(main-[1-6]|detail-[1-8]|sku-[1-9][0-9]?)$/.test(key)) return '单张编号须为 main-1…6、detail-1…8 或 sku-1…99。';
 }
 return Object.keys(value.slots||{}).length>40?'单张覆盖最多 40 项。':'';
}

function SizeRow({label,value,onChange}) {
 const [custom,setCustom]=useState(!options.some(item=>item.value===value));
 const [width='',height='']=String(value||'').split('x');
 return <div className="image-size-row"><strong>{label}</strong>
  <AnimatedSelect ariaLabel={`${label}尺寸`} value={custom?'custom':value} options={[...options,{value:'custom',label:'自定义宽高'}]} onChange={next=>{setCustom(next==='custom');if(next!=='custom')onChange(next);}}/>
  {custom&&<div className="image-size-custom"><label>宽（像素）<input aria-label={`${label}宽度`} inputMode="numeric" value={width} onChange={event=>onChange(`${event.target.value}x${height}`)}/></label><span>×</span><label>高（像素）<input aria-label={`${label}高度`} inputMode="numeric" value={height} onChange={event=>onChange(`${width}x${event.target.value}`)}/></label></div>}
 </div>;
}

export function ImageSizeFields({value,onChange}) {
 const [slotKey,setSlotKey]=useState('main-1');
 return <div className="image-size-fields">
  {groups.map(([key,label])=><SizeRow key={key} label={label} value={value[key]} onChange={size=>onChange({...value,[key]:size})}/>)}
  <fieldset><legend>单张覆盖（可选）</legend><p>仅覆盖指定编号，其余图片沿用分组设置。不会增加生成张数。</p>
   {Object.entries(value.slots||{}).map(([key,size])=><div key={key}><SizeRow label={key} value={size} onChange={next=>onChange({...value,slots:{...value.slots,[key]:next}})}/><button type="button" className="secondary-button compact" onClick={()=>{const slots={...value.slots};delete slots[key];onChange({...value,slots});}}>移除 {key} 覆盖</button></div>)}
   <div className="image-size-add"><input aria-label="单张图片编号" placeholder="例如 main-2" value={slotKey} onChange={event=>setSlotKey(event.target.value.trim().toLowerCase())}/><button type="button" className="secondary-button compact" disabled={!/^(main-[1-6]|detail-[1-8]|sku-[1-9][0-9]?)$/.test(slotKey)||Object.keys(value.slots||{}).length>=40} onClick={()=>onChange({...value,slots:{...value.slots,[slotKey]:value.slots?.[slotKey]||value[slotKey.startsWith('detail-')?'detail_images':slotKey.startsWith('sku-')?'sku_images':'main_images']}})}>添加单张设置</button></div>
  </fieldset>
 </div>;
}

export function ImageSizePicker({value,onChange,disabled=false,locked=false}) {
 const [open,setOpen]=useState(false),[selection,setSelection]=useState(defaults);
 const close=useCallback(()=>setOpen(false),[]);
 useEffect(()=>{if(disabled||locked)setOpen(false);},[disabled,locked]);
 const error=validateSizeChoices(selection);
 return <>
  <button type="button" className="agent-image-size-trigger" aria-haspopup="dialog" disabled={disabled||locked} title={locked?'请先拒绝旧审批，再修改尺寸':'选择分组尺寸或单张尺寸'} onClick={()=>{setSelection({...defaults,...value,slots:{...value?.slots}});setOpen(true);}}><ImageIcon size={15}/> 生图设置{value&&Object.keys(value).length?' · 已选择':''}</button>
  {locked&&<small>修改尺寸请先拒绝当前生图审批。</small>}
  {open&&createPortal(<Modal open={open} onClose={close} id="image-size-dialog" title="生图尺寸设置" description="Skill 仅推荐尺寸，你的选择优先。这里显示实际提交给模型的像素宽高，不会自动替换。" footer={<><button type="button" className="secondary-button" onClick={close}>取消</button><button type="button" className="primary-button" disabled={Boolean(error)||disabled||locked} onClick={()=>{onChange(selection);close();}}>应用到本次需求</button></>}>
   <ImageSizeFields value={selection} onChange={setSelection}/>
   <p className="image-size-note">默认按主图、详情图、SKU 图分别推荐，可修改。对话中明确指定的尺寸优先于此处设置；最终尺寸和张数会在人工审批中列出。保存设置不等于批准生成。</p>
   {error&&<p role="alert" className="image-size-error">{error}</p>}
  </Modal>,document.body)}
 </>;
}
