export function nativeJobActions(job,uncertain=false,now=Date.now()){
 const c=job?.confirmation;
 const expires=c?.expires_at;
 const expiry=expires?Date.parse(/(?:Z|[+-]\d\d:\d\d)$/.test(expires)?expires:expires+'Z'):Infinity;
 const stopped=!job||job.dispatch_started||uncertain;
 return {approve:!stopped&&job.status==='waiting_confirmation'&&c?.status==='pending'&&expiry>now,
 dispatch:!stopped&&job.status==='queued'&&c?.status==='approved'};
}
const names={
 'xinghe-ecommerce-creative-image-ark':'星河创意商品图',
 'xinghe-ecommerce-detail-ark':'星河电商详情',
 'xinghe-crossborder-detail-3-ark':'星河跨境详情',
 'xinghe-amazon-visual-suite-ark':'星河亚马逊 A+',
 'xinghe-model-image-generation-ark':'星河模特图',
 'xinghe-reference-image-remix-3-ark':'星河参考图二创',
 'xinghe-scene-image-generator-ark':'星河场景图',
 'xinghe-wanneng-shengtu-3-0-ark':'星河万能生图',
};
export const skillDisplayName=name=>names[name]||name||'设计规则待核对';
export const nativeJobImage=job=>job?.images?.filter(image=>image.status==='completed'&&image.file_available&&image.file_url).at(-1);
