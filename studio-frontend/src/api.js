// 并入工作台后，本应用挂在 `/studio` 下（原来是自己占 8142 端口 + 根路径）。
// 基址从构建配置 `base` 推导：挂载时 '/studio/' → '/studio'；独立跑时 '/' → ''。
// 这样后端换成任何前缀都不用改调用点 —— 改一处 vite.config.js 就够。
// `?.` 是为了让这个模块在 **Node 里也能 import**（Node 没有 import.meta.env）——
// 这样 state.js 里的纯函数（例如 pickUsableModel）就能用 node --test 直接测，
// 不必为了一个默认值去起浏览器。Vite 侧行为不变（BASE_URL 依然是 '/studio/'）。
const BASE = (import.meta.env?.BASE_URL || '/').replace(/\/$/, '');

export async function api(path,options={}){
  const headers=options.body instanceof FormData?{}:{'Content-Type':'application/json'};
  const response=await fetch(BASE+'/api'+path,{...options,headers:{...headers,...options.headers}});
  let data;try{data=await response.json();}catch{throw new Error('服务返回异常，请刷新状态后核对。');}
  if(!response.ok){const detail=data.detail;throw new Error(Array.isArray(detail)?detail.map(x=>x.msg).join('；'):(detail||'请求失败'));}
  return data;
}
export const post=(path,data)=>api(path,{method:'POST',body:JSON.stringify(data)});
export {BASE};
