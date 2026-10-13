import React, {useId, useState} from 'react';
import {fieldLabel} from '../../utils/fieldLabels';
import {informationPrefill} from '../../data/informationPrefill';
import './information-form.css';

const choices = {
 style:['白底简洁','生活场景','工业风','极简风'],
 tone:['专业严谨','简洁直接','亲切自然'],
 output_preference:['表格优先','图文结合','简要结论'],
};
const labels={style:'画面风格',tone:'文案语气',output_preference:'输出偏好',reference_file_ids:'商品参考图',logo:'Logo 要求'};
const fileFields=new Set(['file_ids','reference_file_ids']);
export function InformationForm({confirmation,known={},busy=false,onSubmit,onUpload,hasFiles=false}) {
 const [values,setValues]=useState({});
 const [submitting,setSubmitting]=useState(false);
 const [notice,setNotice]=useState('');
 const prefix=useId();
 if(confirmation?.action_type!=='provide_information' || !confirmation.missing_fields?.length)return null;
 const fields=[...new Set(confirmation.missing_fields)];
 const valueFor=field=>values[field] ?? informationPrefill(field,known).value;
 const filled=fields.filter(field=>!fileFields.has(field) && valueFor(field).trim());
 const submit=async event=>{
  event.preventDefault();
  if(busy||submitting||(!filled.length&&!hasFiles))return;
  const text=['补充信息：',...filled.map(field=>`${labels[field]||fieldLabel(field)}（${field}）：${valueFor(field).trim()}`),...(hasFiles?['请结合本次上传的附件补充缺失信息。']:[])].join('\n');
  setSubmitting(true);setNotice('');
  try {
   const sent=await onSubmit(text,filled.length ? {confirmation_id:confirmation.id,version:confirmation.version,values:Object.fromEntries(filled.map(field=>[field,valueFor(field).trim()]))} : null);
   if(sent) setValues(current=>({...current,...Object.fromEntries(filled.map(field=>[field,'']))}));
   else setNotice('未提交成功，填写内容已保留。');
  } catch {setNotice('未提交成功，填写内容已保留。');}
  finally {setSubmitting(false);}
 };
 return <form className="agent-information-form" onSubmit={submit} aria-label="补充任务信息">
  <strong>请填写缺少的信息</strong><small>可以分次补充；提交信息不代表批准执行。</small>
  {fields.some(field=>informationPrefill(field,known).source)&&<div className="agent-prefill-sources">{fields.map(field=>{const entry=informationPrefill(field,known);return entry.source?<small key={field}>{fieldLabel(field)} · {values[field]!==undefined?'本次手动填写（原来源：'+entry.source+'）':entry.source}</small>:null;})}</div>}
  <fieldset disabled={busy||submitting}><div className="agent-information-fields">{fields.map(field=>fileFields.has(field)?
   <div key={field}><span>{labels[field]||fieldLabel(field)}</span><button type="button" onClick={onUpload}>上传资料</button><small>上传完成后再提交；参考图是否必需以当前任务为准。</small></div>:
   <label key={field}>{labels[field]||fieldLabel(field)}<input aria-label={labels[field]||fieldLabel(field)} value={valueFor(field)} maxLength={4000} list={choices[field]?`${prefix}-${field}`:undefined} onChange={event=>setValues(current=>({...current,[field]:event.target.value}))} placeholder={choices[field]?'选择或填写自定义内容':'填写已知内容，可暂留空'} />{choices[field]&&<datalist id={`${prefix}-${field}`}>{choices[field].map(option=><option key={option} value={option}/>)}</datalist>}</label>
  )}</div><button type="submit" disabled={!filled.length&&!hasFiles}>{submitting?'提交中…':'提交已填信息'}</button></fieldset>
  {notice&&<small role="alert">{notice}</small>}
 </form>;
}
