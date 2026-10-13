import React from 'react';

export function TextQualityStatus({quality}) {
  const labels={not_checked:'文字尚未核对',unavailable:'文字检查不可用',needs_review:'文字检查未通过',marketing_verified:'指定文案区域已通过识别比对'};
  const status=quality?.status || 'not_checked';
  return <div role="status"><small>{labels[status] || '正在检查文字'}{quality?.packaging_status==='unverified'?' · 商品标签仍需核对':''}</small>
    {quality?.scope&&<p>{quality.scope}</p>}
    {quality?.product_review&&<p>商品视觉审核：{quality.product_review.product_status==='consistent'?'模型未发现明显结构变化，仍需人工验收':quality.product_review.product_status==='mismatch'?'发现商品变化，未通过':'未能确认一致性'}。{quality.product_review.issues?.join('；')}</p>}
    {quality?.layout && <p>{quality.layout.status==='candidate_checked'?'留白、边界、字号与对比度检查已通过；仍需目测人物和服装。':quality.layout.error || '版面仍需检查'}</p>}
    {quality?.corrected_url && <p><a href={`${quality.corrected_url}?inline=true`} target="_blank" rel="noreferrer">查看自动排字校正版</a>{' · '}<a href={quality.corrected_url} download>下载校正版</a></p>}
    {quality?.regions && <details><summary>文字核对记录</summary>{quality.regions.map(region=><p key={region.id}>{region.after.status==='match'?'✓':'待核对'} {region.before.expected}：原识别“{region.before.observed || '未识别'}” → {region.after.observed || '未确认'}</p>)}</details>}
  </div>;
}
