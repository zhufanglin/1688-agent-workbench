import React from 'react';
import {AnimatedSelect} from './AnimatedSelect';
export function ImageModelSummary({configuration,size,error='',modelId='configured-default',imageType='main',onModelChange,onSizeChange,choiceError=''}){
 if(error)return <span className="image-model-summary" role="status">生图配置读取失败，请重新选择样式重试。</span>;
 if(!configuration)return <span className="image-model-summary" role="status">正在读取生图模型…</span>;
 const models=configuration.image_models || [];
 const selected=models.find(model=>model.id===modelId);
 const sizes=selected?.sizes?.[imageType] || [size];
 return <span className="image-model-summary" aria-label="当前生图模型与参数">
  {onModelChange && models.length ? <AnimatedSelect ariaLabel="选择生图模型" value={modelId} options={models.map(model=>({value:model.id,label:model.label+(model.ready?'':' · 未配置')}))} onChange={onModelChange}/> : <strong>{configuration.image_model}</strong>}
  {onSizeChange ? <AnimatedSelect ariaLabel="选择生成尺寸" value={size} options={[...new Set([size,...sizes])].map(value=>({value,label:value+(sizes.includes(value)?'':' · 不支持，请选择')}))} onChange={onSizeChange}/> : <span>{size}</span>}
  <span>最多修正 3 轮</span>{(!configuration.ready||selected?.ready===false)&&<span>配置未就绪</span>}{(!sizes.includes(size)||choiceError)&&<span role="alert">{choiceError||'所选模型不支持当前尺寸，请重新选择尺寸。'}</span>}
 </span>;
}
