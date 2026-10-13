export const imageStyles = [
 {id:'main',label:'商品主图',size:'1024x1024',request:'生成一张商品主图'},
 {id:'scene',label:'场景图',size:'1024x1024',request:'生成一张生活场景商品图'},
 {id:'detail',label:'电商详情长图',size:'1440x3120',request:'生成一张完整电商详情长图'},
];
export function styleMessage(text,styleId,size){
 const style=imageStyles.find(s=>s.id===styleId);
 return style?`${style.request}，尺寸 ${size || style.size}。\n我的要求：${text}`:text;
}
