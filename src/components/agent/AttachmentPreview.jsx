import React,{useEffect,useState} from 'react';

export function AttachmentPreview({file}){
 const [localUrl,setLocalUrl]=useState('');
 const [failed,setFailed]=useState(false);
 const id=file.serverId || (file.status ? null : file.id);
 const name=file.name||file.original_name||'图片附件';
 const mime=file.mime_type||file.mimeType||'';
 const isImage=mime.startsWith('image/')||(!mime&&/\.(png|jpe?g|webp|gif|avif|bmp)$/i.test(name));
 useEffect(()=>{
  if(!isImage||!file.localFile)return;
  const url=URL.createObjectURL(file.localFile);setLocalUrl(url);
  return()=>{URL.revokeObjectURL(url);setLocalUrl('');};
 },[file.localFile,isImage]);
 const content=id?`/api/files/${encodeURIComponent(id)}/content?inline=true`:localUrl;
 useEffect(()=>setFailed(false),[content]);
 const visual=isImage&&content&&!failed?<img src={content} alt={name} loading="lazy" onError={()=>setFailed(true)}/>:null;
 const label=<><span className="attachment-filename">{name}</span>{failed&&<small>图片暂时无法预览</small>}</>;
 return content?<a className={`attachment-preview ${isImage?'is-image':''}`} href={content} target="_blank" rel="noopener noreferrer" aria-label={isImage?`查看原图：${name}`:name}>{visual}{label}</a>:<span className="attachment-preview">{label}</span>;
}
