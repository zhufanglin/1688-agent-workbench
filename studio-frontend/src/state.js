import {BASE} from './api.js';

// 画面文案（copy_mode/copy_text）已按用户要求删除：那是**独立于需求的第二个真相来源**，
// 需求写"下面写限时5折"、面板却停在"不添加文案"时，提示词里两句话同时出现，
// 而且面板赢、用户看不见。现在文案由后端 `copy.derive_copy(brief)` **从需求推导**，
// 界面只回显结果（见 BriefTools 下方那行只读说明），不再提供填写入口。
export const activeStatuses = new Set(['queued','planning','generating','reviewing','correcting']);
export const statusLabel = {awaiting_approval:'待确认',queued:'排队中',planning:'正在构思',generating:'正在生成',reviewing:'正在检查',correcting:'正在修正',completed:'已生成',needs_review:'需要核对',failed_or_uncertain:'未完成，请核对'};
export function initialDraft(){return {brief:'',references:[],template_id:'auto',skill_id:'auto',asset_type:'auto',model_id:'image25',size:'1024x1024',ai_plan:true,auto_review:false,max_iterations:0};}
// 并入工作台时的改动：草稿原来写死 `model_id:'image25'`（gpt-image-2.5）。
// 服务器上这把钥匙没有、而 ARK 的三把 seedream 是好的，于是界面一打开就指着
// 一个"未配置"的模型（用户实测报「gpt-image-2.5 未配置」，提交还会得 503）。
// 这里在**目录读回之后**把不可用的默认换成第一个可用的；当前已是可用的就不动。
// 不算静默替换：模型选择框本来就显示当前选的是哪一个，确认弹窗里也列着"图片模型"。
export function pickUsableModel(draft,models){
  if(!Array.isArray(models)||!models.length)return {};
  const current=models.find(m=>m.id===draft.model_id);
  if(current&&current.ready)return {};
  const usable=models.find(m=>m.ready);
  return usable?{model_id:usable.id}:{};
}
export function changeModel(draft,model){return {...draft,model_id:model.id,size:model.sizes.includes(draft.size)?draft.size:''};}
// 示例自带的 model_id 若不可用，就**沿用当前已选**（当前已选已被 pickUsableModel 校正），
// 否则点了示例又会掉回那个不可用的 image25。
export function useExample(draft,example){return {...draft,template_id:example.template_id,skill_id:example.skill_id,asset_type:example.asset_type||'auto',brief:example.brief,size:example.size,model_id:example.model_id||draft.model_id||'image25'};}
export function editPayload(job,output,instruction,requestId){return {...job.request,request_id:requestId,parent_id:job.id,parent_output_id:output,edit_instruction:instruction,ai_plan:false,max_iterations:0,auto_review:false};}
export function draftFromJob(job){const {request_id,parent_id,parent_output_id,edit_instruction,...draft}=job.request;return {...initialDraft(),...draft,references:(draft.references||[]).map(r=>({...r,url:`${BASE}/api/files/`+r.file_id,name:'原始参考图'}))};}
export const sizeLabel = s => ({'1024x1024':'1:1 方形','2048x2048':'1:1 高清','1440x1800':'4:5 竖版','1440x3120':'详情长图'}[s]||s);
